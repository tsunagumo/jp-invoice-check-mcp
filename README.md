<!-- mcp-name: com.tunagumo/jp-invoice-check -->
# jp-invoice-check — 日本のインボイス点検 MCP サーバー

ChatGPT・Claude などの AI が、日本の **適格請求書(インボイス)** を正しく点検・作成できるようにする MCP サーバーです。

- 請求書が **消費税法の記載事項** を満たしているかを点検し、直す所を日本語で返します
- 消費税額の **端数処理が「1枚の請求書につき税率ごとに1回」** になっているかを計算で確かめます(よくある「明細ごとに丸めて足す」間違いを見つけます)
- **登録番号(T＋13桁)** の形と、法人番号の検査用数字を確かめ、国税庁の公表サイトで照合するURLを返します
- **外へ通信しません・鍵(APIキー)は要りません・Python 標準ライブラリだけ** で動きます

## 道具(ツール)

| 名前 | すること |
|---|---|
| `check_invoice` | 請求書の項目(発行者・登録番号・取引年月日・明細・税率ごとの合計と税額・交付先)を受け取り、記載事項と税額を点検 |
| `check_registration_number` | 登録番号の形・法人番号の検査用数字・公表サイトの照合URL |
| `calc_invoice_tax` | 明細から、税率ごとの合計と正しい消費税額を計算(切り捨て/四捨五入/切り上げ) |
| `invoice_requirements` | 適格請求書・適格簡易請求書に書く項目の一覧(出どころURLつき) |

AI は請求書の画像や文から項目を読み取り、`check_invoice` に渡して使います。

## 点検すること

適格請求書(`kind: standard`)

1. 発行する事業者の氏名又は名称と登録番号
2. 取引年月日(期間でも可)
3. 取引内容(軽減税率の対象品目である旨 = 8%の品の印と説明)
4. 税率ごとに区分して合計した対価の額と適用税率(明細の合計と合うか)
5. 税率ごとに区分した消費税額等(端数処理が税率ごとに1回か)
6. 書類の交付を受ける事業者の氏名又は名称

適格簡易請求書(`kind: simplified`・レシートなど)は 6 を省略でき、5 は「税額か税率のどちらか」で合格にします。

## 使い方

Python 3.10 以上で動きます(ほかの部品は要りません)。

### インストールせずに使う(uv)

```bash
uvx jp-invoice-check-mcp
```

### pip で入れる

```bash
pip install jp-invoice-check-mcp
jp-invoice-check   # 標準入出力で待ち受け(MCP の stdio)
```

### Claude Code

```bash
claude mcp add jp-invoice-check -- uvx jp-invoice-check-mcp
```

### Claude Desktop(`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "jp-invoice-check": {
      "command": "uvx",
      "args": ["jp-invoice-check-mcp"]
    }
  }
}
```

uv が無い時は `pip install jp-invoice-check-mcp` のあと、`"command": "jp-invoice-check"`・`"args": []` にします。

### 入力の例

```json
{
  "kind": "standard",
  "issuer_name": "株式会社サンプル",
  "registration_number": "T1180301018771",
  "transaction_date": "2026-12-19",
  "recipient_name": "山田商店",
  "price_mode": "tax_excluded",
  "reduced_rate_note": "※は軽減税率対象",
  "lines": [
    {"description": "お米 5kg ※", "amount": 3000, "rate": 8, "reduced_mark": true},
    {"description": "包装紙", "amount": 1505, "rate": 10}
  ],
  "rate_totals": [
    {"rate": 10, "total": 1505, "tax": 150},
    {"rate": 8, "total": 3000, "tax": 240}
  ]
}
```

## 確かめ方

```bash
python -m pytest tests -q
```

国税庁の資料の計算例(Q&A 問57・法人番号の検査用数字の例)をテストに入れています。

## 出どころ

- 消費税法 第57条の4 — https://laws.e-gov.go.jp/law/363AC0000000108
- 国税庁 インボイス制度の概要 — https://www.nta.go.jp/taxes/shiraberu/zeimokubetsu/shohi/keigenzeiritsu/invoice_about.htm
- 国税庁 インボイスQ&A 問57(端数処理) — https://www.nta.go.jp/taxes/shiraberu/zeimokubetsu/shohi/keigenzeiritsu/pdf/qa/57.pdf
- 国税庁 法人番号の検査用数字 — https://www.houjin-bangou.nta.go.jp/documents/checkdigit.pdf
- 国税庁 適格請求書発行事業者公表サイト — https://www.invoice-kohyo.nta.go.jp/

## 注意

この道具は記載事項と計算の**形の点検**です。登録が今も有効かは公表サイトで、個別の税務の判断は税理士・税務署でご確認ください。個人事業者の登録番号は作り方が公表されていないため、形(T＋13桁)だけを確かめます。

---

## English (short)

An MCP server that lets AI assistants validate Japanese qualified invoices (適格請求書) under the Consumption Tax Act Art. 57-4: required fields, per-rate totals, and the "round once per tax rate per invoice" rule (NTA Q&A #57), plus registration-number (T + 13 digits) format and corporate-number check-digit validation. Offline, no API keys, Python standard library only. Tools: `check_invoice`, `check_registration_number`, `calc_invoice_tax`, `invoice_requirements`.

Install: `uvx jp-invoice-check-mcp` or `pip install jp-invoice-check-mcp`. MCP Registry name: `com.tunagumo/jp-invoice-check`.

## ライセンス

MIT

---

作成: ツナグモ / Tsunagumo — https://tunagumo.com
