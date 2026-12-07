# n8n に WF03（Authentik リアルタイム監査）と WF04（復旧後ポストモーテム自動生成）を追加した

状態： 運用中（完了：Authentik リアルタイム監査ルール・WF03・WF04・WF01 復旧連動・ROI シード追加・実機 E2E 検証済み）

## 決定

`stacks/n8n/` のワークフロー自動化を拡張し、リアルタイム認証監査（`WF03`）と障害復旧後の振り返り自動化（`WF04`）を既存の `infra-rag-mcp`・さくらの AI Engine・`cred-github-issues`・Discord 基盤へ統合した。

1. **`WF03`: Authentik セキュリティ監査リアルタイム検知（[wf03-authentik-security-audit.json](../../stacks/n8n/workflows/wf03-authentik-security-audit.json) / [configure_authentik_audit.py](../../stacks/n8n/configure_authentik_audit.py)）**
   - Authentik 2026.8.5 に `NotificationWebhookMapping`（`n8n-wf03-security-headers` / `n8n-wf03-security-body`）・`NotificationTransport`（`n8n-wf03-security-webhook`・`send_once=True`）・`ExpressionPolicy`（`policy-n8n-wf03-security-audit`）・`NotificationRule`（`notify-n8n-wf03-security-audit`）を冪等配備
   - 監視対象を高シグナル事象（`login_failed`・`suspicious_request`・`impersonation_started`・`password_set`・`secret_view`・`secret_rotate`・`user_write`・Break-glass `akadmin` ログイン・MFA/認証器や `user`/`group`/`token` の削除）へ絞り、通常ログインのノイズを除外
   - `WF03` 側で決定論的にリスク判定（`high` / `medium` / `low`）し、`infra-rag-mcp`＋さくらの AI Engine で初動評価を生成して Discord へ即時警告する。**`high` 事象のみ** `example-user/home-infra-sanitized` へラベル `security` / `automated-triage` 付きで Issue を起票し、同日同一イベントは `<!-- ak-sec:<action>:<user>:<YYYY-MM-DD> -->` で重複抑止する
   - Webhook ボディは構造化フィールドのみ抽出し、生の `event.context`（秘密情報混入リスク）は送信しない
2. **`WF04`: 障害復旧後ポストモーテム下書き自動生成（[wf04-incident-postmortem-draft.json](../../stacks/n8n/workflows/wf04-incident-postmortem-draft.json)）**
   - `WF01` の復旧フロー（Issue 自動クローズ成功後）から、深刻度 `Average` 以上（`nseverity >= 3` または `force_postmortem=true`）の場合のみ `http://127.0.0.1:5678/webhook/incident-postmortem`（`X-Webhook-Token` 認証）を自動呼び出しする
   - 対象 Issue 本文・全コメント・作成〜クローズ継続時間・関連設計書 RAG を収集し、「事象サマリ・タイムライン・事実と推定を分けた根本原因・再発防止案・参照設計書」の下書きを Issue コメントへ自動追記し Discord へ通知する
   - `<!-- wf04-postmortem-draft -->` マーカーによる冪等ガードを持ち、再実行時は LLM を呼ばず `already_drafted` で終了する
3. **Caddy・ROI 計測の同期**
   - [stacks/caddy/Caddyfile](../../stacks/caddy/Caddyfile) の `@n8n_bypass` へ `/webhook/authentik-security`・`/webhook/incident-postmortem` を追加（いずれも `X-Webhook-Token` 必須・無認証 `403`、Web UI は Authentik Forward Auth＋MFA 維持）
   - [stacks/data-platform/dbt/seeds/workflow_roi_assumptions.csv](../../stacks/data-platform/dbt/seeds/workflow_roi_assumptions.csv) へ `wf03AuthentikSecurityAudit`（`10 分/回`）と `wf04IncidentPostmortemDraft`（`20 分/回`）を追加

## 理由

- **日次バッチの 24 時間遅延を解消**：Step 1 の `04:00` バッチだけでは不審ログインや Break-glass 利用の検知が最大 1 日遅れる。Authentik のネイティブ Notification Webhook を使うことで追加常駐コンテナゼロのまま数秒以内のリアルタイム検知を実現できた
- **既存クレデンシャルと隔離境界の維持**：`WF03`・`WF04` とも既存の `cred-github-issues`（`example-user/home-infra-sanitized` `Issues: Read and write` 限定）・`cred-infra-rag-mcp`・`cred-sakura-ai`・`cred-discord-webhook` だけで完結し、権限拡大や新規秘密情報管理を増やさずに済んだ
- **無料枠の保護**：`WF03` は高シグナル事象のみ発火、`WF04` は `Average` 以上＋冪等ガード付きに限定し、さくらの AI Engine 月 3,000 回枠を圧迫しない

## 落とした案

- **Authentik の全イベント（通常 `login` / `authorize_application` を含む）を n8n へ流す案**：日常利用のたびに LLM と通知が走り、無料枠消費とアラート疲れを引き起こすため落とした
- **全 `Warning` 復旧でも毎回ポストモーテムを生成する案**：一過性の軽微な警告で Issue コメントと LLM 消費が膨らむため、`Average` 以上（または手動呼び出し）に限定した
- **ホスト側 Python cron で Authentik API を毎分ポーリングする案**：定期ポーリングは負荷と遅延の割に実益が薄く、Authentik 標準のイベント駆動 Webhook＋Policy の方が設計も実務知見も優れるため落とした

## 実機検証結果

- `configure_authentik_audit.py` の初回実行および再実行（冪等性 `updated`・`send_once: true`）と Caddyfile 無停止リロード・`n8n` 全 4 ワークフロー `active = t` を確認
- Authentik `policy-n8n-wf03-security-audit` の 5 ケース判定テスト全件合格（通常 `infra-admin` ログイン `False`・通常モデル更新 `False`・Break-glass `akadmin` ログイン `True`・`login_failed` `True`・MFA 認証器削除 `True`）
- 無認証リクエスト拒否（`WF03` / `WF04` とも `HTTP 403`）を確認
- **`WF03` 実機 E2E**：`login_failed`（`medium`）のドライランで Issue 起票スキップ＋RAG 参照＋AI 評価を確認。高リスク `akadmin` ログインで Issue [`#16`](https://github.com/example-user/home-infra-sanitized/issues/2) の新規起票（`created`・ラベル `security` / `automated-triage`）→ 同日再送の重複抑止追記（`deduped_commented`）→ Discord 即時警告まで確認（検証後クローズ済み）
- **`WF04` 実機 E2E**：復旧済みテスト Issue [`#15`](https://github.com/example-user/home-infra-sanitized/issues/1) に対し、継続時間算出・RAG 参照・AI ポストモーテム下書き追記（`posted`）・Discord 通知を確認。2 回目実行で `<!-- wf04-postmortem-draft -->` 冪等ガードにより LLM 呼び出しなしで `already_drafted` を返すことも確認
- `infra-dwh-pipeline:local` を再ビルドし、`workflow_roi_assumptions.csv` へ追加した `WF03`（`10 分/回`）・`WF04`（`20 分/回`）の ROI シード反映準備を完了
