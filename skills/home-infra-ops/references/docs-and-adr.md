# ドキュメント・ADR・構成図の更新手順

## 1. ドキュメントの原則（`docs/*.md`）

- **1 ドキュメント 1 トピック**を守る。既存トピックに収まる内容は新規ファイルを作らず該当文書を更新する。
- ファイル先頭（タイトル直下）に状態を明記する。
  - `状態： 設計`（未構築・構想段階）
  - `状態： 構築済み`（構築・検証完了）
  - `状態： 運用中`（定常運用中。確認日や実測値を併記する）
  - `状態： 方針`（ルール・移行方針など）
- 機器構成や設定の実態が変わったときは、設計書（`docs/target-architecture.md` 等）ではなく現況文書（`docs/devices.md`・`docs/network.md`・各運用文書）を更新する。
- 詳細設計を `README.md` に直書きしない。`README.md` は目次・全体像・現況サマリ・スタック一覧の同期に留める。

## 2. ADR（意思決定記録）の書き方

- ファイル名：`docs/decisions/YYYY-MM-DD-<slug>.md`（小文字英数字とハイフン）。
- 必須セクション構成：
  1. `# YYYY-MM-DD <決定内容がひと目で分かる見出し>`
  2. `状態： 設計 / 構築済み / 運用中 / 方針`
  3. `## 背景`（制約・解決したい課題）
  4. `## 決定内容`（採用した構成・具体パラメータ・安全ガード）
  5. `## 落とした案と理由`（比較検討して不採用とした案と根拠。省略しない）
  6. `## 検証結果`（実測・テスト結果。未実施なら未実施と明記）
  7. `## 関連ファイル`（相対リンクで対象スクリプト・設計書・Ansible 等を列挙）
- ADR 追加後は `README.md` の `## 決定の記録` 先頭（新しい順）へリンクを追加する。

## 3. 構成図（`docs/diagrams/`）の更新と注意点

- 構成図は [`caru-ini/stack-diagram`](https://github.com/caru-ini/stack-diagram) を使い、`docs/diagrams/<name>.html` とライト版 PNG のみ（`render_png.py --single`）を出力して Markdown へ埋め込む。ダーク PNG は作らない。
- **重要（タイムアウト防止）**：`docs/diagrams/*.html` には巨大な `data:font/woff2;base64` 行が埋め込まれている。`read_file` やエディタで先頭から丸読みしない。構造を確認するときは必ず base64 行を除外する。

```bash
python3 -c '
from pathlib import Path
p = Path("docs/diagrams/network.html")
for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
    if "data:font/" not in line and "base64," not in line:
        print(f"{i}: {line}")
' | head -n 120
```

## 4. `README.md` 同期チェックリスト

変更に応じて次を同期する（不要な節は触らない）。

- `## ドキュメント`：新規 `docs/*.md` の追加、状態や確認日の更新
- `## 決定の記録`：新規 ADR を最上部へ追加
- `## 現況`：稼働サービス・確認日・構成変更の要約を更新
- `## スタック・ジョブ定義`：新規 `stacks/`・`scripts/`・`skills/` の追加や役割変更を反映
