import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jp_invoice_check import core, server  # noqa: E402


# ---------------- 登録番号

@pytest.mark.parametrize("num", ["T1180301018771", "t1180301018771", "Ｔ１１８０３０１０１８７７１", "T1-1803-0101-8771", "T8700110005901"])
def test_registration_corporate_form(num):
    r = core.check_registration_number(num)
    assert r["format_ok"] is True
    assert r["status"] == "ok_corporate_form"
    assert r["lookup_url"].endswith("selRegNo=" + r["normalized"][1:])


def test_check_digit_official_examples():
    # 国税庁 checkdigit.pdf の例(会社法人等番号 700110005901 → 8)・トヨタ自動車
    assert core.corporate_check_digit("700110005901") == 8
    assert core.corporate_check_digit("180301018771") == 1


def test_registration_not_corporate_form_is_warning_not_error():
    r = core.check_registration_number("T2180301018771")
    assert r["format_ok"] is True
    assert r["status"] == "ok_not_corporate_form"


def test_registration_missing_t_and_bad_length():
    r = core.check_registration_number("1180301018771")
    assert r["format_ok"] is False and r["status"] == "missing_T"
    r = core.check_registration_number("T118030101877")
    assert r["format_ok"] is False and r["status"] == "bad_format"
    assert core.check_registration_number("")["status"] == "missing"


# ---------------- 税額

def test_calc_qa57_example_tax_included():
    r = core.calc_tax(
        [{"description": "牛肉", "amount": 40000, "rate": 8}, {"description": "割り箸", "amount": 60000, "rate": 10}],
        "tax_included", "floor",
    )
    by = {row["rate"]: row for row in r["by_rate"]}
    assert by[10]["tax"] == 5454
    assert by[8]["tax"] == 2962


@pytest.mark.parametrize("how,expect", [("floor", 31), ("round", 32), ("ceil", 32)])
def test_rounding_modes(how, expect):
    lines = [{"description": f"品{i}", "amount": 105, "rate": 10} for i in range(3)]
    assert core.calc_tax(lines, "tax_excluded", how)["by_rate"][0]["tax"] == expect


def test_round_half_up_exact():
    assert core._round(core.Fraction(5, 2), "round") == 3
    assert core._round(core.Fraction(-5, 2), "round") == -3
    assert core._round(core.Fraction(-5, 2), "floor") == -3
    assert core._round(core.Fraction(-5, 2), "ceil") == -2


def test_bad_rate_rejected():
    with pytest.raises(core.InputError):
        core.calc_tax([{"description": "x", "amount": 100, "rate": 5}])


# ---------------- 請求書の点検

def good_invoice(**over):
    inv = {
        "kind": "standard",
        "issuer_name": "株式会社サンプル",
        "registration_number": "T1180301018771",
        "transaction_date": "2026-12-19",
        "recipient_name": "山田商店",
        "price_mode": "tax_excluded",
        "reduced_rate_note": "※は軽減税率対象",
        "lines": [
            {"description": "お米 5kg ※", "amount": 3000, "rate": 8, "reduced_mark": True},
            {"description": "包装紙", "amount": 1505, "rate": 10},
        ],
        "rate_totals": [{"rate": 10, "total": 1505, "tax": 150}, {"rate": 8, "total": 3000, "tax": 240}],
    }
    inv.update(over)
    return inv


def test_good_invoice_passes():
    r = core.check_invoice(good_invoice())
    assert r["ok"], r["errors"]
    assert set(r["passed"]) >= {"issuer", "date", "description", "rate_totals", "tax", "recipient"}
    assert r["rounding_detected"] == ["切り捨て"]


def test_missing_recipient_standard_vs_simplified():
    r = core.check_invoice(good_invoice(recipient_name=""))
    assert not r["ok"] and any(e["item"] == "recipient" for e in r["errors"])
    r = core.check_invoice(good_invoice(recipient_name="", kind="simplified"))
    assert r["ok"], r["errors"]


def test_simplified_rate_only_without_tax_is_ok():
    inv = good_invoice(kind="simplified", recipient_name="",
                       rate_totals=[{"rate": 10, "total": 1505}, {"rate": 8, "total": 3000}])
    assert core.check_invoice(inv)["ok"]
    inv_std = good_invoice(rate_totals=[{"rate": 10, "total": 1505}, {"rate": 8, "total": 3000}])
    r = core.check_invoice(inv_std)
    assert not r["ok"] and any(e["item"] == "tax" for e in r["errors"])


def test_unmarked_reduced_item_is_error():
    inv = good_invoice(reduced_rate_note="",
                       lines=[{"description": "お米 5kg", "amount": 3000, "rate": 8},
                              {"description": "包装紙", "amount": 1505, "rate": 10}])
    r = core.check_invoice(inv)
    assert not r["ok"] and any(e["item"] == "description" for e in r["errors"])


def test_per_line_rounding_mistake_detected():
    lines = [{"description": f"部品{i}", "amount": 105, "rate": 10, "tax": 10} for i in range(3)]
    inv = good_invoice(reduced_rate_note="", lines=lines, rate_totals=[{"rate": 10, "total": 315, "tax": 30}])
    r = core.check_invoice(inv)
    assert not r["ok"]
    assert [e["item"] for e in r["errors"]] == ["tax"]
    assert "31円" in r["errors"][0]["message"]


def test_total_mismatch_and_wrong_tax():
    inv = good_invoice(rate_totals=[{"rate": 10, "total": 1500, "tax": 150}, {"rate": 8, "total": 3000, "tax": 250}])
    r = core.check_invoice(inv)
    msgs = " ".join(e["message"] for e in r["errors"])
    assert "1,500円" in msgs and "250円" in msgs


def test_declared_rounding_must_match():
    inv = good_invoice(rounding="ceil")  # 1505*10% = 150.5 → 切り上げなら151
    r = core.check_invoice(inv)
    assert not r["ok"] and any("151円" in e["message"] for e in r["errors"])


def test_missing_rate_in_totals():
    inv = good_invoice(rate_totals=[{"rate": 10, "total": 1505, "tax": 150}])
    r = core.check_invoice(inv)
    assert any("8%の品の合計額" in e["message"] for e in r["errors"])


@pytest.mark.parametrize("d,ok", [("2026-12-19", True), ("2026年12月19日", True), ("令和8年12月19日", True),
                                  ("2026-12-01〜2026-12-31", True), ("2026-12", True), ("昨日", False), ("2026-02-30", False)])
def test_dates(d, ok):
    assert core._parse_date(d) is ok


def test_requirements_lists():
    assert len(core.invoice_requirements("standard")["items"]) == 6
    simp = core.invoice_requirements("simplified")["items"]
    assert any(not i["required"] for i in simp)


# ---------------- サーバー(JSON-RPC)

def test_handle_initialize_and_list():
    r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
    assert r["result"]["protocolVersion"] == "2025-06-18"
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert {t["name"] for t in tools} == {"check_invoice", "check_registration_number", "calc_invoice_tax", "invoice_requirements"}
    assert all("_fn" not in t for t in tools)


def test_handle_call_and_errors():
    r = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": "check_registration_number", "arguments": {"number": "T8700110005901"}}})
    assert r["result"]["isError"] is False
    assert r["result"]["structuredContent"]["status"] == "ok_corporate_form"
    r = server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                       "params": {"name": "calc_invoice_tax", "arguments": {"lines": "x"}}})
    assert r["result"]["isError"] is True
    r = server.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}})
    assert r["error"]["code"] == -32602
    assert server.handle({"jsonrpc": "2.0", "id": 6, "method": "foo"})["error"]["code"] == -32601


def test_stdio_roundtrip_subprocess():
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "check_invoice", "arguments": good_invoice()}},
    ]
    data = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in msgs).encode("utf-8")
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    p = subprocess.run([sys.executable, "-m", "jp_invoice_check"], input=data, capture_output=True, env=env, timeout=30)
    lines = [json.loads(x) for x in p.stdout.decode("utf-8").splitlines() if x.strip()]
    assert len(lines) == 2
    assert lines[0]["result"]["protocolVersion"] == server.SUPPORTED_PROTOCOLS[0]
    assert lines[1]["result"]["structuredContent"]["ok"] is True
