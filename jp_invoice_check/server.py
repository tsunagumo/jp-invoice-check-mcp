"""MCPサーバー(stdio)。Python標準ライブラリだけで動く。

外へ通信しない・鍵を読まない・ファイルを書かない。標準入力の JSON-RPC に答えるだけ。
"""
from __future__ import annotations

import json
import sys
from typing import Any, Callable

from . import core

SERVER_NAME = "jp-invoice-check"
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = (
    "日本のインボイス(適格請求書・適格簡易請求書)を点検する道具です。"
    "請求書の画像や文から項目を読み取ったら check_invoice に構造化して渡してください。"
    "登録番号だけなら check_registration_number、正しい税額の計算は calc_invoice_tax。"
    "結果は形の点検で、登録が有効かは lookup_url の公表サイトで、税務の判断は専門家で確かめるよう利用者に伝えてください。"
)

_LINE_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string", "description": "品名・取引内容"},
        "amount": {"type": "integer", "description": "その行の金額(円・price_mode に合わせ税抜か税込)"},
        "rate": {"type": "integer", "enum": [10, 8], "description": "税率(%)"},
        "reduced_mark": {"type": "boolean", "description": "8%の品に『軽減税率対象』の印(※など)が付いているか"},
        "tax": {"type": "integer", "description": "その行に書かれた税額(書かれている時だけ)"},
    },
    "required": ["description", "amount", "rate"],
}

_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS: list[dict] = [
    {
        "name": "check_invoice",
        "title": "インボイスの記載事項と税額の点検",
        "description": (
            "日本の適格請求書(インボイス)・適格簡易請求書が、消費税法の記載事項(登録番号・取引年月日・"
            "軽減税率の印・税率ごとの合計と税率・税率ごとの税額・交付先)を満たすか、税額の端数処理が"
            "『税率ごとに1回』の形で合っているかを点検し、直す所を日本語で返す。外へ通信しない。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["standard", "simplified"],
                         "description": "standard=適格請求書 / simplified=適格簡易請求書(レシートなど)"},
                "issuer_name": {"type": "string", "description": "発行する事業者の名前"},
                "registration_number": {"type": "string", "description": "登録番号(例 T1234567890123)"},
                "transaction_date": {"type": "string", "description": "取引年月日か期間(例 2026-12-19 / 2026-12-01〜2026-12-31)"},
                "recipient_name": {"type": "string", "description": "交付先(相手)の名前"},
                "price_mode": {"type": "string", "enum": ["tax_excluded", "tax_included"],
                               "description": "金額が税抜か税込か(既定 tax_excluded)"},
                "rounding": {"type": "string", "enum": ["floor", "round", "ceil"],
                             "description": "端数処理の方法(分かる時だけ。無ければ3つのどれかに合えば合格)"},
                "reduced_rate_note": {"type": "string", "description": "印の説明の文(例『※は軽減税率対象』)"},
                "lines": {"type": "array", "items": _LINE_SCHEMA, "description": "明細"},
                "rate_totals": {
                    "type": "array",
                    "description": "請求書に書かれた税率ごとの合計と税額",
                    "items": {
                        "type": "object",
                        "properties": {
                            "rate": {"type": "integer", "enum": [10, 8]},
                            "total": {"type": "integer", "description": "その税率の対価の合計(円)"},
                            "tax": {"type": "integer", "description": "その税率の消費税額等(円)"},
                        },
                    },
                },
            },
            "required": ["lines"],
        },
        "annotations": _RO,
        "_fn": lambda a: core.check_invoice(a),
    },
    {
        "name": "check_registration_number",
        "title": "インボイスの登録番号の形の点検",
        "description": (
            "登録番号が『T＋13桁』の形か、法人番号の検査用数字と合うかを確かめ、国税庁の公表サイトで"
            "照合するURLを返す(このサーバーは通信しない)。全角・ハイフン入りも受け付ける。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"number": {"type": "string", "description": "登録番号"}},
            "required": ["number"],
        },
        "annotations": _RO,
        "_fn": lambda a: core.check_registration_number(a.get("number")),
    },
    {
        "name": "calc_invoice_tax",
        "title": "インボイスの正しい税額の計算",
        "description": (
            "明細から、税率ごとの合計と消費税額等を『1枚の請求書につき税率ごとに1回の端数処理』"
            "(国税庁Q&A問57)で計算する。請求書を作る時に使う。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lines": {"type": "array", "items": _LINE_SCHEMA},
                "price_mode": {"type": "string", "enum": ["tax_excluded", "tax_included"]},
                "rounding": {"type": "string", "enum": ["floor", "round", "ceil"]},
            },
            "required": ["lines"],
        },
        "annotations": _RO,
        "_fn": lambda a: core.calc_tax(a.get("lines"), a.get("price_mode") or "tax_excluded",
                                       a.get("rounding") or "floor"),
    },
    {
        "name": "invoice_requirements",
        "title": "インボイスに書く項目の一覧",
        "description": "適格請求書・適格簡易請求書に書かなければならない項目と注意点を、出どころのURLつきで返す。",
        "inputSchema": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": ["standard", "simplified"]}},
        },
        "annotations": _RO,
        "_fn": lambda a: core.invoice_requirements(a.get("kind") or "standard"),
    },
]

_BY_NAME: dict[str, dict] = {t["name"]: t for t in TOOLS}


def _public_tool(t: dict) -> dict:
    return {k: v for k, v in t.items() if not k.startswith("_")}


def _result(rid: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _call_tool(params: dict) -> dict:
    name = params.get("name")
    args = params.get("arguments") or {}
    tool = _BY_NAME.get(name)
    if tool is None:
        raise KeyError(name)
    fn: Callable[[dict], Any] = tool["_fn"]
    try:
        data = fn(args)
    except core.InputError as e:
        return {"content": [{"type": "text", "text": f"入力の形が違います: {e}"}], "isError": True}
    except (KeyError, TypeError, ValueError) as e:
        return {"content": [{"type": "text", "text": f"入力を読めませんでした: {e}"}], "isError": True}
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}],
        "structuredContent": data,
        "isError": False,
    }


def handle(msg: Any) -> dict | None:
    """1通の JSON-RPC に答える(通知なら None)。"""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    method = msg.get("method")
    rid = msg.get("id")
    is_notification = "id" not in msg
    params = msg.get("params") or {}

    if is_notification:
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return _result(rid, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "日本のインボイス点検", "version": core.VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": [_public_tool(t) for t in TOOLS]})
    if method == "tools/call":
        try:
            return _result(rid, _call_tool(params))
        except KeyError:
            return _error(rid, -32602, f"Unknown tool: {params.get('name')}")
    if method in ("resources/list", "prompts/list"):
        key = method.split("/")[0]
        return _result(rid, {key: []})
    return _error(rid, -32601, f"Method not found: {method}")


def main() -> None:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    for raw in iter(stdin.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out: Any = _error(None, -32700, "Parse error")
        else:
            if isinstance(msg, list):
                out = [r for r in (handle(m) for m in msg) if r is not None] or None
            else:
                out = handle(msg)
        if out is not None:
            stdout.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
            stdout.flush()


if __name__ == "__main__":
    main()
