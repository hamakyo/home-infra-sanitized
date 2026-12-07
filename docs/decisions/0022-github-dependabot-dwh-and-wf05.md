# GitHub Dependabot アラートを infra_dwh と n8n WF05（CRITICAL/HIGH 差分）へ統合した

状態： 運用中（完了：GraphQL＋REST 2 段階収集・dbt 差分マート 2 本・除外テスト・MCP 拡張・WF05 合流・実機検証済み）

## 決定

個人 GitHub リポジトリの依存関係脆弱性（Dependabot アラート）を既存の `infra_dwh`（Step 4 GitHub 収集）と `n8n` `WF05` へ統合した。

1. **軽量 2 段階収集（[stacks/data-platform/pipeline/ingest.py](../../stacks/data-platform/pipeline/ingest.py)）**
   - 既存の読取専用 Fine-grained PAT（`GITHUB_ANALYTICS_TOKEN`）へ `Dependabot alerts: Read-only` を付与
   - GraphQL 1 リクエストで非アーカイブ・非 fork・個人情報リポジトリ除外（`HARD_EXCLUDED_GITHUB_REPOS`）の Dependabot 有効かつ未解決アラートありリポジトリだけを特定し、対象リポジトリのみ REST API（`/dependabot/alerts?state=open`）で全件取得して `raw.github_dependabot_alerts` へ日次 `merge` 取込する
2. **dbt 差分マート＆個人情報リポジトリ除外ゲート**
   - [mart_github_dependabot_delta.sql](../../stacks/data-platform/dbt/models/marts/mart_github_dependabot_delta.sql)：直近 2 日スナップショットを比較し、初回は `baseline`、2 日目以降の新規 `critical`/`high` のみを `is_actionable_delta = TRUE` とする（既存バックログの大量誤報を防止）
   - [mart_github_dependabot_by_repo.sql](../../stacks/data-platform/dbt/models/marts/mart_github_dependabot_by_repo.sql)：リポジトリ別の未解決件数・深刻度内訳（`critical`/`high`/`medium`/`low`）・エコシステムを集計
   - [assert_no_excluded_github_repos.sql](../../stacks/data-platform/dbt/tests/assert_no_excluded_github_repos.sql) へ `raw.github_dependabot_alerts` と `mart_github_dependabot_delta` の `private-sensitive-repo=0` 強制テストを追加
3. **Read-Only MCP＆`WF05` 合流（[server.py](../../stacks/data-platform/rag_mcp/server.py) / [wf05-cve-delta-patch-triage.json](../../stacks/n8n/workflows/wf05-cve-delta-patch-triage.json)）**
   - `infra-rag-mcp` の `get_vulnerability_delta_report` へ Dependabot サマリと `CRITICAL`/`HIGH` 差分を追加（`rag_reader` 隔離境界を維持）
   - `WF05` の発火条件へ `github_dependabot_delta_critical_high_count > 0` を合流し、検知時は Fleet 端末側と GitHub リポジトリ側を 1 本の週次 `vulnerability` Issue と Discord 通知へまとめて出力する

## 理由

- **API コスト最小化**：全 82 repo へ REST を 82 回叩く代わりに GraphQL 1 回で対象 repo（現時点 2 repo）へ絞ることで、API 消費と実行時間を数秒に抑えられる
- **既存バックログでのアラート疲れ防止**：初回取込（`example-app-repo` 116 件・`example-portfolio-repo` 2 件）を `baseline` 扱いとし、以後の `CRITICAL`/`HIGH` 新規差分だけを `WF05` で通知する設計により運用負荷を軽く保てる
- **個人情報境界の徹底**：`ingest.py` のハードコード除外と `dbt test` の二重ゲートを Dependabot テーブルにも適用し、`infra-admin/private-sensitive-repo` の混入を構造的に防いだ

## 落とした案

- **全 82 repo へ REST API で総当たり取得する案**：Dependabot 未設定の 79 repo へ毎回 `404`/`403` リクエストを投げる無駄が大きいため落とした
- **`MEDIUM` / `LOW` や既存バックログも毎回 Discord / Issue 起票する案**：`example-app-repo` 単体でも 116 件あり通知過多になるため、`CRITICAL`/`HIGH` の前日比新規差分のみ自動起票とした
- **Dependabot PR の自動マージまで n8n で行う案**：最小権限原則（`GITHUB_ANALYTICS_TOKEN` は読取専用）と破壊的変更リスク回避のため、PR 生成は GitHub 標準の Dependabot security updates へ任せ、自宅基盤側は横断可視化と高深刻度検知に徹する方針とした

## 実機検証結果

- 単体テスト `test_ingest_retry.py`（5/5 合格）および本番 `ingest.py` 実行で `raw.github_dependabot_alerts` **118 件**（Link ヘッダによるカーソルページング取得）を確認
- `dbt run`（35 モデル）および `dbt test` 全 **`PASS=84 / WARN=0 / ERROR=0`**（`assert_no_excluded_github_repos` による `private-sensitive-repo=0` 検証含む）を確認
- `rag_reader` 権限で `mart.mart_github_dependabot_by_repo`（`example-app-repo`: 未解決 116 件［CRITICAL 2・HIGH 60・MEDIUM 44・LOW 10］、`example-portfolio-repo`: 未解決 2 件［MEDIUM 2］）および初回全 118 件 `delta_status=baseline` を確認
- `WF05` ドライラン E2E で `HTTP 200`・`gh_dependabot_open_total=118`・`gh_dependabot_open_critical_high=62`・`gh_dependabot_delta_critical_high_count=0`（初回バックログ抑止）・Fleet＋GitHub Dependabot 統合 AI パッチトリアージ生成まで完走を確認
