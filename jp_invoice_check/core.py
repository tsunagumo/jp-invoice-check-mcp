"""日本のインボイス(適格請求書)の点検ロジック。

外へ通信しない・鍵を持たない・標準ライブラリだけ。
税務の判断や申告の代わりではなく、記載事項と計算の形の点検だけを行う。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from fractions import Fraction
from typing import Any

VERSION = "0.1.0"

SOURCES = {
    "law": {
        "title": "消費税法 第57条の4(適格請求書発行事業者の義務)",
        "url": "https://laws.e-gov.go.jp/law/363AC0000000108",
    },
    "nta_about": {
        "title": "国税庁 適格請求書等保存方式(インボイス制度)の概要",
        "url": "https://www.nta.go.jp/taxes/shiraberu/zeimokubetsu/shohi/keigenzeiritsu/invoice_about.htm",
    },
    "nta_qa57": {
        "title": "国税庁 インボイス制度に関するQ&A 問57(消費税額等の端数処理)",
        "url": "https://www.nta.go.jp/taxes/shiraberu/zeimokubetsu/shohi/keigenzeiritsu/pdf/qa/57.pdf",
    },
    "kohyo": {
        "title": "国税庁 適格請求書発行事業者公表サイト",
        "url": "https://www.invoice-kohyo.nta.go.jp/",
    },
    "corp_number": {
        "title": "国税庁 法人番号の検査用数字(チェックデジット)の計算方法",
        "url": "https://www.houjin-bangou.nta.go.jp/documents/checkdigit.pdf",
    },
}

DISCLAIMER = (
    "この結果は記載事項と計算の形の自動点検です。登録が今も有効かは公表サイトで、"
    "個別の税務の判断は税理士・税務署でご確認ください。"
)

ALLOWED_RATES = (10, 8)
ROUNDINGS = ("floor", "round", "ceil")
ROUNDING_JA = {"floor": "切り捨て", "round": "四捨五入", "ceil": "切り上げ"}

KIND_STANDARD = "standard"
KIND_SIMPLIFIED = "simplified"

REQUIREMENTS = {
    KIND_STANDARD: [
        {"id": "issuer", "label": "発行する事業者の氏名又は名称と登録番号", "required": True},
        {"id": "date", "label": "取引年月日", "required": True},
        {"id": "description", "label": "取引内容(軽減税率の対象品目である旨)", "required": True},
        {"id": "rate_totals", "label": "税率ごとに区分して合計した対価の額(税抜又は税込)と適用税率", "required": True},
        {"id": "tax", "label": "税率ごとに区分した消費税額等", "required": True},
        {"id": "recipient", "label": "書類の交付を受ける事業者の氏名又は名称", "required": True},
    ],
    KIND_SIMPLIFIED: [
        {"id": "issuer", "label": "発行する事業者の氏名又は名称と登録番号", "required": True},
        {"id": "date", "label": "取引年月日", "required": True},
        {"id": "description", "label": "取引内容(軽減税率の対象品目である旨)", "required": True},
        {"id": "rate_totals", "label": "税率ごとに区分して合計した対価の額(税抜又は税込)", "required": True},
        {"id": "tax_or_rate", "label": "税率ごとに区分した消費税額等 又は 適用税率(どちらか一方でよい)", "required": True},
        {"id": "recipient", "label": "書類の交付を受ける事業者の氏名又は名称(省略できる)", "required": False},
    ],
}


class InputError(ValueError):
    """呼び出し側の入力の形が違うとき。"""


# ---------------------------------------------------------------- 小さな道具

def _norm(text: Any) -> str:
    if text is None:
        return ""
    return unicodedata.normalize("NFKC", str(text)).strip()


def _blank(text: Any) -> bool:
    return _norm(text) == ""


def _to_int_yen(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise InputError(f"{field} は円の整数で入れてください")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != int(value):
            raise InputError(f"{field} は円の整数で入れてください(小数は不可): {value}")
        return int(value)
    s = _norm(value).replace(",", "").replace("円", "").replace("¥", "").replace("\\", "")
    if re.fullmatch(r"-?\d+", s or "x"):
        return int(s)
    raise InputError(f"{field} は円の整数で入れてください: {value!r}")


def _to_rate(value: Any, field: str) -> int:
    s = _norm(value).replace("%", "").replace("％", "")
    if re.fullmatch(r"\d+", s or "x"):
        return int(s)
    raise InputError(f"{field} は 10 か 8 で入れてください: {value!r}")


def _round(x: Fraction, how: str) -> int:
    if how == "floor":
        return x.numerator // x.denominator
    if how == "ceil":
        return -((-x.numerator) // x.denominator)
    if how == "round":  # 四捨五入(0.5は大きい方へ・マイナスは絶対値で)
        sign = -1 if x < 0 else 1
        a = abs(x) + Fraction(1, 2)
        return sign * (a.numerator // a.denominator)
    raise InputError(f"rounding は {', '.join(ROUNDINGS)} のどれかです: {how!r}")


def _tax_exact(amount: int, rate: int, price_mode: str) -> Fraction:
    if price_mode == "tax_excluded":
        return Fraction(amount * rate, 100)
    if price_mode == "tax_included":
        return Fraction(amount * rate, 100 + rate)
    raise InputError("price_mode は tax_excluded(税抜) か tax_included(税込) です")


# ---------------------------------------------------------------- 登録番号

def corporate_check_digit(base12: str) -> int:
    """法人番号の検査用数字(先頭の1桁)を、残り12桁から計算する。"""
    if not re.fullmatch(r"\d{12}", base12):
        raise InputError("12桁の数字が必要です")
    total = 0
    for n, ch in enumerate(reversed(base12), start=1):
        total += int(ch) * (1 if n % 2 == 1 else 2)
    return 9 - (total % 9)


def check_registration_number(number: Any) -> dict:
    raw = _norm(number)
    s = re.sub(r"[\s\-‐−ー]", "", raw).upper()
    result: dict[str, Any] = {
        "input": number,
        "normalized": None,
        "format_ok": False,
        "corporate_number_form": None,
        "status": "",
        "message": "",
        "lookup_url": None,
        "sources": [SOURCES["nta_about"], SOURCES["corp_number"], SOURCES["kohyo"]],
    }
    if not s:
        result.update(status="missing", message="登録番号が書かれていません。『T＋13桁の数字』が必要です。")
        return result
    if re.fullmatch(r"\d{13}", s):
        result.update(
            status="missing_T",
            message="先頭の『T』がありません。登録番号は『T＋13桁の数字』で書きます。",
            normalized="T" + s,
        )
        s = "T" + s
    elif not re.fullmatch(r"T\d{13}", s):
        digits = re.sub(r"\D", "", s)
        result.update(
            status="bad_format",
            message=f"『T＋13桁の数字』の形ではありません(数字が{len(digits)}桁)。",
        )
        return result
    else:
        result.update(normalized=s)

    digits = s[1:]
    result["lookup_url"] = f"https://www.invoice-kohyo.nta.go.jp/regno-search/detail?selRegNo={digits}"
    is_corp = int(digits[0]) == corporate_check_digit(digits[1:]) if digits[0] != "0" else False
    result["corporate_number_form"] = is_corp
    if result["status"] == "missing_T":
        result["format_ok"] = False
        return result
    result["format_ok"] = True
    if is_corp:
        result.update(
            status="ok_corporate_form",
            message="形は正しく、法人番号の検査用数字とも合っています(法人の登録番号の形)。"
            "登録が今も有効かは公表サイトで確かめてください。",
        )
    else:
        result.update(
            status="ok_not_corporate_form",
            message="『T＋13桁』の形は正しいですが、法人番号の検査用数字とは合いません。"
            "個人事業者などの番号(作り方は公表されていない)か、写し間違いです。公表サイトで照合してください。",
        )
    return result


# ---------------------------------------------------------------- 税額の計算

def _parse_lines(lines: Any) -> list[dict]:
    if not isinstance(lines, list):
        raise InputError("lines は明細の配列で入れてください")
    out = []
    for i, ln in enumerate(lines):
        if not isinstance(ln, dict):
            raise InputError(f"lines[{i}] は {{description, amount, rate}} の形で入れてください")
        rate = _to_rate(ln.get("rate", 10), f"lines[{i}].rate")
        item = {
            "index": i,
            "description": _norm(ln.get("description")),
            "amount": _to_int_yen(ln.get("amount"), f"lines[{i}].amount"),
            "rate": rate,
            "reduced_mark": bool(ln.get("reduced_mark", False)),
        }
        if ln.get("tax") is not None:
            item["tax"] = _to_int_yen(ln.get("tax"), f"lines[{i}].tax")
        out.append(item)
    return out


def calc_tax(lines: Any, price_mode: str = "tax_excluded", rounding: str = "floor") -> dict:
    """税率ごとに合計してから1回だけ端数処理する正しい計算(Q&A問57の形)。"""
    if rounding not in ROUNDINGS:
        raise InputError(f"rounding は {', '.join(ROUNDINGS)} のどれかです")
    parsed = _parse_lines(lines)
    bad = sorted({ln["rate"] for ln in parsed if ln["rate"] not in ALLOWED_RATES})
    if bad:
        raise InputError(f"税率は10%か8%だけです(入力: {bad})")
    by_rate: dict[int, int] = {}
    for ln in parsed:
        by_rate[ln["rate"]] = by_rate.get(ln["rate"], 0) + ln["amount"]
    rows = []
    for rate in sorted(by_rate, reverse=True):
        total = by_rate[rate]
        tax = _round(_tax_exact(total, rate, price_mode), rounding)
        if price_mode == "tax_excluded":
            excl, incl = total, total + tax
        else:
            excl, incl = total - tax, total
        rows.append({
            "rate": rate,
            "label": f"{rate}%対象" + ("(軽減税率)" if rate == 8 else ""),
            "total_stated": total,
            "total_tax_excluded": excl,
            "total_tax_included": incl,
            "tax": tax,
        })
    return {
        "price_mode": price_mode,
        "rounding": rounding,
        "rounding_ja": ROUNDING_JA[rounding],
        "by_rate": rows,
        "grand_total_tax_included": sum(r["total_tax_included"] for r in rows),
        "grand_tax": sum(r["tax"] for r in rows),
        "note": "端数処理は1枚の請求書につき税率ごとに1回(商品ごとに処理して足すのは不可)。",
        "sources": [SOURCES["nta_qa57"]],
    }


# ---------------------------------------------------------------- 請求書の点検

def _parse_date(text: str) -> bool:
    s = _norm(text)
    if not s:
        return False
    m = re.fullmatch(r"(\d{4})[-/年.](\d{1,2})(?:[-/月.](\d{1,2})日?)?月?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
        try:
            date(y, mo, d)
            return True
        except ValueError:
            return False
    era = re.fullmatch(r"(令和|R)\s*(\d{1,2}|元)[年.](\d{1,2})月?(?:(\d{1,2})日?)?", s)
    if era:
        y = 2018 + (1 if era.group(2) == "元" else int(era.group(2)))
        try:
            date(y, int(era.group(3)), int(era.group(4) or 1))
            return True
        except ValueError:
            return False
    # 期間(例: 2026-12-01〜2026-12-31)
    parts = re.split(r"[〜~～\-]{1}(?=\s*(?:\d{4}|令和|R))", s)
    if len(parts) == 2:
        return _parse_date(parts[0]) and _parse_date(parts[1])
    return False


def check_invoice(invoice: Any) -> dict:
    if not isinstance(invoice, dict):
        raise InputError("invoice はオブジェクト(JSON)で入れてください")
    kind = _norm(invoice.get("kind") or KIND_STANDARD)
    if kind not in (KIND_STANDARD, KIND_SIMPLIFIED):
        raise InputError("kind は standard(適格請求書) か simplified(適格簡易請求書) です")
    price_mode = _norm(invoice.get("price_mode") or "tax_excluded")
    if price_mode not in ("tax_excluded", "tax_included"):
        raise InputError("price_mode は tax_excluded(税抜) か tax_included(税込) です")
    rounding = invoice.get("rounding")
    rounding = _norm(rounding) if rounding else None
    if rounding and rounding not in ROUNDINGS:
        raise InputError(f"rounding は {', '.join(ROUNDINGS)} のどれかです")

    errors: list[dict] = []
    warnings: list[dict] = []
    passed: list[str] = []

    def err(item: str, msg: str, src: str = "nta_about") -> None:
        errors.append({"item": item, "message": msg, "source": SOURCES[src]["url"]})

    def warn(item: str, msg: str, src: str = "nta_about") -> None:
        warnings.append({"item": item, "message": msg, "source": SOURCES[src]["url"]})

    # ① 発行者と登録番号
    reg = check_registration_number(invoice.get("registration_number"))
    if _blank(invoice.get("issuer_name")):
        err("issuer", "発行する事業者の氏名又は名称がありません。")
    if not reg["format_ok"]:
        err("issuer", "登録番号: " + reg["message"])
    elif reg["status"] == "ok_not_corporate_form":
        warn("issuer", "登録番号: " + reg["message"], "kohyo")
    if not _blank(invoice.get("issuer_name")) and reg["format_ok"]:
        passed.append("issuer")

    # ② 取引年月日
    if _blank(invoice.get("transaction_date")):
        err("date", "取引年月日がありません(まとめて請求する時は取引の期間でも可)。")
    elif not _parse_date(invoice.get("transaction_date")):
        err("date", f"取引年月日が日付として読めません: {invoice.get('transaction_date')!r}")
    else:
        passed.append("date")

    # ③ 取引内容・軽減税率の印
    lines = _parse_lines(invoice.get("lines") or [])
    if not lines:
        err("description", "明細(取引内容)がありません。")
    else:
        empty = [ln["index"] for ln in lines if not ln["description"]]
        if empty:
            err("description", f"取引内容が空の明細があります(行 {', '.join(str(i + 1) for i in empty)})。")
        bad_rates = sorted({ln["rate"] for ln in lines if ln["rate"] not in ALLOWED_RATES})
        if bad_rates:
            err("rate_totals", f"税率は10%か8%だけです(入力: {bad_rates})。")
        reduced = [ln for ln in lines if ln["rate"] == 8]
        has_note = not _blank(invoice.get("reduced_rate_note"))
        unmarked = [ln["index"] for ln in reduced if not ln["reduced_mark"]]
        if reduced and unmarked and not has_note:
            err(
                "description",
                "軽減税率(8%)の品に『軽減税率の対象である旨』がありません"
                f"(行 {', '.join(str(i + 1) for i in unmarked)})。"
                "品名に※などの印を付け、『※は軽減税率対象』と書き添えます。",
            )
        elif reduced and unmarked and has_note:
            warn(
                "description",
                f"『{_norm(invoice.get('reduced_rate_note'))}』の説明はありますが、印の付いていない8%の明細があります"
                f"(行 {', '.join(str(i + 1) for i in unmarked)})。どの品が対象か分かるか確かめてください。",
            )
        elif reduced and not has_note:
            warn("description", "8%の品に印はありますが、印が何を表すか(例『※は軽減税率対象』)の説明が入力にありません。")
        if not empty and not (reduced and unmarked and not has_note):
            passed.append("description")

    # ④⑤ 税率ごとの合計・税率・税額
    stated = invoice.get("rate_totals") or []
    if not isinstance(stated, list):
        raise InputError("rate_totals は [{rate, total, tax}] の配列で入れてください")
    stated_by_rate: dict[int, dict] = {}
    for i, row in enumerate(stated):
        if not isinstance(row, dict):
            raise InputError(f"rate_totals[{i}] は {{rate, total, tax}} の形で入れてください")
        r = _to_rate(row.get("rate"), f"rate_totals[{i}].rate") if row.get("rate") not in (None, "") else None
        stated_by_rate[r if r is not None else -(i + 1)] = {
            "rate": r,
            "total": _to_int_yen(row["total"], f"rate_totals[{i}].total") if row.get("total") not in (None, "") else None,
            "tax": _to_int_yen(row["tax"], f"rate_totals[{i}].tax") if row.get("tax") not in (None, "") else None,
        }

    computed = None
    rounding_detected = None
    good_lines = [ln for ln in lines if ln["rate"] in ALLOWED_RATES]
    if good_lines:
        computed = calc_tax([{k: ln[k] for k in ("description", "amount", "rate")} for ln in good_lines],
                            price_mode, rounding or "floor")
        line_rates = sorted({ln["rate"] for ln in good_lines}, reverse=True)
        totals_ok = True
        tax_ok = True
        matched_roundings: set[str] | None = None
        for rate in line_rates:
            line_sum = sum(ln["amount"] for ln in good_lines if ln["rate"] == rate)
            row = stated_by_rate.get(rate)
            if row is None:
                if any(k < 0 for k in stated_by_rate):
                    err("rate_totals", "税率ごとの合計に『適用税率』が書かれていません。")
                else:
                    err("rate_totals", f"{rate}%の品の合計額(税率ごとに区分した合計)が書かれていません。")
                totals_ok = tax_ok = False
                continue
            if row["total"] is None:
                err("rate_totals", f"{rate}%の合計額がありません。")
                totals_ok = False
            elif row["total"] != line_sum:
                err("rate_totals", f"{rate}%の合計額 {row['total']:,}円 が明細の合計 {line_sum:,}円 と合いません。")
                totals_ok = False

            if row["tax"] is None:
                if kind == KIND_STANDARD:
                    err("tax", f"{rate}%の消費税額等がありません(適格請求書では税率ごとの税額が必要)。")
                    tax_ok = False
                continue
            base = row["total"] if row["total"] is not None else line_sum
            exact = _tax_exact(base, rate, price_mode)
            ok_ways = {how for how in ROUNDINGS if _round(exact, how) == row["tax"]}
            if rounding:
                if rounding not in ok_ways:
                    expect = _round(exact, rounding)
                    err("tax", f"{rate}%の消費税額 {row['tax']:,}円 は、合計{base:,}円から{ROUNDING_JA[rounding]}で計算した "
                               f"{expect:,}円 と合いません。", "nta_qa57")
                    tax_ok = False
            elif not ok_ways:
                cands = "・".join(f"{ROUNDING_JA[h]} {_round(exact, h):,}円" for h in ROUNDINGS)
                err("tax", f"{rate}%の消費税額 {row['tax']:,}円 が、合計{base:,}円からの計算({cands})のどれとも合いません。",
                    "nta_qa57")
                tax_ok = False
            if ok_ways:
                matched_roundings = ok_ways if matched_roundings is None else matched_roundings & ok_ways

            # 商品ごとに端数処理して足していないか
            per_line_taxes = [ln.get("tax") for ln in good_lines if ln["rate"] == rate]
            if all(t is not None for t in per_line_taxes) and per_line_taxes:
                sum_line_tax = sum(per_line_taxes)
                if sum_line_tax == row["tax"] and not ok_ways:
                    if errors and errors[-1]["item"] == "tax" and "どれとも合いません" in errors[-1]["message"]:
                        errors.pop()  # 同じ税額の間違いを2回言わない
                    right = _round(exact, rounding or "floor")
                    err("tax", f"{rate}%の税額 {row['tax']:,}円 は、明細ごとに端数処理した税額を足した物です。"
                               f"端数処理は税率ごとに1回なので、合計{base:,}円から計算し直すと "
                               f"{right:,}円({ROUNDING_JA[rounding or 'floor']})になります。", "nta_qa57")
                elif sum_line_tax != row["tax"]:
                    warn("tax", f"明細ごとの税額の合計({sum_line_tax:,}円)と{rate}%の税額({row['tax']:,}円)が違います。"
                                "明細の税額は参考の表示と分かる形にしてください。", "nta_qa57")

        if kind == KIND_SIMPLIFIED:
            has_tax = all(stated_by_rate.get(r, {}).get("tax") is not None for r in line_rates)
            has_rate = all(r in stated_by_rate for r in line_rates)
            if not has_tax and not has_rate:
                err("tax_or_rate", "税率ごとの消費税額等か適用税率の、どちらかが必要です。")
            elif tax_ok:
                passed.append("tax_or_rate")
        elif tax_ok and all(stated_by_rate.get(r, {}).get("tax") is not None for r in line_rates):
            passed.append("tax")
        if totals_ok:
            passed.append("rate_totals")
        if matched_roundings and not rounding:
            rounding_detected = sorted(matched_roundings, key=ROUNDINGS.index)
        extra = [k for k in stated_by_rate if k >= 0 and k not in line_rates]
        if extra:
            warn("rate_totals", f"明細に無い税率の合計があります: {extra}")

    # ⑥ 交付先
    if _blank(invoice.get("recipient_name")):
        if kind == KIND_STANDARD:
            err("recipient", "交付先(相手)の氏名又は名称がありません。")
    else:
        passed.append("recipient")

    return {
        "kind": kind,
        "kind_ja": "適格請求書" if kind == KIND_STANDARD else "適格簡易請求書",
        "ok": not errors,
        "summary": ("記載事項と計算の点検は合格です。" if not errors
                    else f"直す所が{len(errors)}件あります。"),
        "errors": errors,
        "warnings": warnings,
        "passed": passed,
        "registration_number": reg,
        "computed": computed,
        "rounding_detected": [ROUNDING_JA[h] for h in rounding_detected] if rounding_detected else None,
        "requirements": REQUIREMENTS[kind],
        "disclaimer": DISCLAIMER,
        "sources": [SOURCES["law"], SOURCES["nta_about"], SOURCES["nta_qa57"]],
    }


def invoice_requirements(kind: str = KIND_STANDARD) -> dict:
    kind = _norm(kind or KIND_STANDARD)
    if kind not in REQUIREMENTS:
        raise InputError("kind は standard(適格請求書) か simplified(適格簡易請求書) です")
    return {
        "kind": kind,
        "kind_ja": "適格請求書" if kind == KIND_STANDARD else "適格簡易請求書",
        "items": REQUIREMENTS[kind],
        "notes": [
            "書類の名前(請求書・納品書・領収書・レシート)は問わない。複数の書類を合わせて記載事項がそろえばよい。",
            "消費税額等の端数処理は、1枚の請求書につき税率ごとに1回。切り捨て・切り上げ・四捨五入は事業者が選べる。",
            "適格簡易請求書を出せるのは、小売・飲食・タクシーなど不特定多数を相手にする事業。",
        ],
        "disclaimer": DISCLAIMER,
        "sources": [SOURCES["law"], SOURCES["nta_about"], SOURCES["nta_qa57"]],
    }
