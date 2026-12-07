# Zabbix 実アラートと n8n WF01 の実接続および GitHub Issue 自動連携

状態： 運用中（完了：Zabbix → n8n WF01 実アラート接続・RAG＋AI トリアージ・GitHub Issue 起票／重複抑止／自動クローズ・Discord 通知まで実機 E2E 検証済み）

## 決定

Zabbix 8.0 LTS の実障害アラート（発生・復旧）を既存の `n8n` ワークフロー `WF01`（`wf01ZabbixRagTriage`）へ直結し、AI 一次トリアージと `example-user/home-infra-sanitized` の GitHub Issue 自動起票・重複抑止・復旧クローズを統合した。

1. **Zabbix 側（[stacks/zabbix/configure_n8n_triage.py](../../stacks/zabbix/configure_n8n_triage.py)）**
   - Webhook メディアタイプ **`n8n WF01 Triage`**（`mediatypeid: 105`・`timeout: 60s`・`maxsessions: 1`・`maxattempts: 2`）を新設し、`stacks/n8n/.env` の `N8N_WEBHOOK_TOKEN`（`X-Webhook-Token`）を付与して `https://n8n.home.example.com/webhook/zabbix-triage` へ発生（`event_value=1`）・復旧（`event_value=0`）イベントを送る
   - 既存アクション **`Report problems to Zabbix administrators`**（`actionid: 3`）の送信メディアを **`Discord`（`mediatypeid: 71`）へ明示固定**し、決定論的 Discord 通知の独立性と二重発火防止を確保する
   - 専用トリガーアクション **`n8n WF01 AI Triage & GitHub Issue`**（`actionid: 7`・条件：`Host group != Home/PC` かつ `Trigger severity >= Warning`・発生＋復旧）を新設し、`n8n WF01 Triage` のみへ配送する
2. **n8n `WF01` 側（[stacks/n8n/workflows/wf01-zabbix-alert-rag-triage.json](../../stacks/n8n/workflows/wf01-zabbix-alert-rag-triage.json)）**
   - **発生イベント（`event_value=1`）**：`infra-rag-mcp`（設計書 RAG 検索＋ライブ統制スナップショット）→ さくらの AI Engine（`preview/DeepSeek-V4.1-Flash-1017`）で一次トリアージを生成 → `example-user/home-infra-sanitized` の未解決 `incident` Issue を `<!-- zbx-trigger:<trigger_id> -->` マーカーで突合し、未起票なら新規 Issue（ラベル `incident`・`automated-triage`）、既存があればコメント追記（重複抑止）→ Discord へ Issue URL 付きでトリアージ要約を通知する
   - **復旧イベント（`event_value=0`）**：LLM を呼ばず（無料枠消費ゼロ）、`<!-- zbx-trigger:<trigger_id> -->` に一致する未解決 `incident` Issue へ復旧コメントを追記し `state=closed`（`state_reason=completed`）で自動クローズした上で Discord へ簡潔に通知する（該当 Issue がない場合は重複通知を抑止）
   - **フェイルセーフ**：さくらの AI Engine のレート制限やタイムアウト、あるいは `GITHUB_ISSUES_TOKEN` 未設定（`401/403`）でもワークフロー全体を落とさず、障害時の Discord 一次トリアージ通知を継続する
3. **GitHub 認証の最小権限分離（[stacks/n8n/configure_github_issue_cred.py](../../stacks/n8n/configure_github_issue_cred.py)）**
   - `example-user/home-infra-sanitized` へラベル `incident`・`automated-triage` を作成済み
   - `n8n` 側の認証情報 `cred-github-issues`（`httpHeaderAuth`）には、`example-user/home-infra-sanitized` のみかつ **`Issues: Read and write` のみ**へ絞った専用 Fine-grained PAT（`stacks/n8n/.env` の `GITHUB_ISSUES_TOKEN`・`chmod 600`）を暗号化登録済み（他 repo `infra-admin/private-sensitive-repo` への到達拒否 `404` も確認済み）

## 理由

- **決定論的アラートと AI 経路の疎結合**：既存 `actionid: 3` を Discord 固定に分離することで、`n8n` や LLM API が停止している状況でも一次監視通知が失われない
- **無料枠と運用ノイズの抑制**：`maxsessions: 1` と復旧時の LLM スキップ、さらにトリガー ID 単位の重複抑止マーカーにより、フラッピング時の Issue 乱立とさくらの AI Engine 無料枠（月 3,000 回）の浪費を防ぐ
- **既存 ROI 計測の継続**：ワークフロー ID（`wf01ZabbixRagTriage`）を維持したまま拡張したため、`infra_dwh`（`mart_automation_roi`）と Grafana `Infra Automation & ROI Analytics` の集計を途切れさせずに引き継げる

## 落とした案

- **既存アクション（`actionid: 3`）の「全メディア送信」に相乗りする案**：`Admin` へ新メディアを足すだけで動くが、AI トリアージ側だけを一時停止する切替が難しく、別アクション追加時に二重発火するリスクが高いため落とした
- **ホスト上の `gh` CLI 用 OAuth トークンを `n8n` へ流用する案**：`gho_*` トークンは全リポジトリに対する `repo`・`workflow`・`read:org` の広域権限を持つため、`n8n` コンテナへ渡すと最小権限原則に反する。専用 Fine-grained PAT（`example-user/home-infra-sanitized` の `Issues: Read and write` 限定）へ分離する方針を選んだ
- **Zabbix 組み込みの GitHub メディアタイプで直接 Issue 起票する案**：Zabbix 単体でも起票は可能だが、`infra-rag-mcp` の設計書根拠・AI 一次トリアージ・重複抑止・復旧クローズ・`n8n` 実行履歴による ROI 計測を一貫管理できないため落とした

## 実機検証結果

- `configure_n8n_triage.py` の初回実行および 2 回目再実行（冪等性 `updated`・`admin_media_count: 2`・`actionid=3` Discord 固定・`actionid=7` 新設）と `zabbix_server -R config_cache_reload` を確認
- `n8n` コンテナ `healthy`・`wf01ZabbixRagTriage` / `wf02DailyGovDigest` とも `active = t`・無認証リクエスト `HTTP 403` を確認
- `WF01` 発生ドライラン（`HTTP 200`・RAG 出典 `docs/backup-design.md`・ライブスナップショット参照＋AI 要約生成）、復旧ドライラン（`HTTP 200`・LLM 不使用）、PAT 未設定時の復旧フェイルセーフ（`HTTP 200`・`github_status: unconfigured_or_forbidden`・非クラッシュ）、および `zabbix-server` コンテナから `https://n8n.home.example.com/webhook/zabbix-triage` への直接到達を確認
- 専用 Fine-grained PAT（`example-user/home-infra-sanitized` `200`・`infra-admin/private-sensitive-repo` `404`）を `stacks/n8n/.env`（`chmod 600`）と `cred-github-issues` へ登録後、実機 3 段階 E2E（発生 #1 新規起票 `created` → 同一 `trigger_id` 発生 #2 重複抑止コメント `deduped_commented` → 復旧イベント自動クローズ `closed`・`COMPLETED`・Discord 通知）を Issue [`#15`](https://github.com/example-user/home-infra-sanitized/issues/1) で完走確認済み

## PAT ローテーション手順

1. GitHub で `example-user/home-infra-sanitized` 単体・権限 `Issues: Read and write` のみの新しい Fine-grained PAT を発行する
2. `ubuntu-desktop` の `/home/infra-admin/dev/home-infra/stacks/n8n/.env`（`chmod 600`）の `GITHUB_ISSUES_TOKEN` を差し替える
3. `python3 /home/infra-admin/dev/home-infra/stacks/n8n/configure_github_issue_cred.py --skip-workflow --restart` を実行して `cred-github-issues` を暗号化更新する
