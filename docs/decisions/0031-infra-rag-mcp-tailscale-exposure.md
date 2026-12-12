# 既存 infra-rag-mcp を Tailscale 閉域の /mcp 限定で開放し 0600 env 読込のローカル stdio ブリッジ経由でボット連携した

状態： 運用中（実機反映・E2E 検証・ボット登録済み）

## 背景

`example-user/home-infra-sanitized` の肥大化対策として先に専用スキル `skills/home-infra-ops/`（Step 1）を整備した。続けて admin-laptop 上の Orca ボットや手元エージェントからも過去 ADR のハイブリッド検索・DWH 統制 KPI・CVE 差分を Read-Only で引けるようにするため、新規 MCP を別立てせず `ubuntu-desktop` 上で稼働中の既存 `infra-rag-mcp`（`stacks/data-platform/rag_mcp/server.py`）を安全に手元へ開放する必要があった（Step 2）。

## 決定内容

1. **公開経路とネットワーク分離（`ubuntu-desktop`）**
   - 窓口 URL：`https://mcp.home.example.com/mcp`（既存ワイルドカード DNS `*.home.example.com` → `100.64.0.10` と Let's Encrypt ワイルドカード TLS を流用、Tailscale IP 限定バインド）
   - パス制限：`stacks/caddy/Caddyfile` に `@mcp host mcp.home.example.com` を追加し、`/mcp` のみを `infra-rag-mcp:8080` へ転送、無認証の `/health` を含むその他全パスを `abort` で遮断する
   - 認証方式：Tailscale 閉域 ＋ `infra-rag-mcp` ネイティブ Bearer トークン認証（`RAG_MCP_TOKEN`、ネイティブ Bearer 認証方式と同様に Authentik `forward_auth` は挟まない）
   - Docker ネットワーク：`stacks/data-platform/compose.yaml` で `infra-rag-mcp` のみを既存 `proxy` ネットワークへ追加する。`caddy` はコンテナ再作成せず無停止 `caddy reload` で反映し、隔離 `opencode` は `opencode-proxy`＋`rag-mcp-net` のまま維持して `proxy`・`infra-dwh-net` への到達不可を保つ
2. **認証トークンとローカル stdio ブリッジ（admin-laptop）**
   - 既存の `RAG_MCP_TOKEN`（`rag_reader` 読取専用、`stacks/data-platform/.env`）を流用し、画面・ログへ出力せず管理端末の `~/.config/home-infra/infra-rag-mcp.env`（`chmod 600`、`ansible-netbox.env` と同配置）へ格納する
   - `orca bot tools add` にカスタム HTTP ヘッダー指定がないため、標準ライブラリのみの軽量ブリッジ `scripts/infra_rag_mcp_bridge.py`（`0600` 権限検査・HTTPS 強制・秘密値非出力・単体テスト 4 件付き）を追加し、`bot.json` やコマンド引数へトークンを持たせずに `infra-rag` として登録する
   - 新規 env ファイルのキー構造（`INFRA_RAG_MCP_URL`・`RAG_MCP_TOKEN`、秘密値非保持）を `data/external-services.yaml` へ追加登録する
3. **公開ツール範囲**
   - 既存の Read-Only 3 ツール（`search_home_infra_knowledge`・`get_infra_governance_snapshot`・`get_vulnerability_delta_report`）のみとし、ファイル編集・Ansible・Docker 操作などの書き込み系ツールは追加しない

## 落とした案と理由

1. **案 B：`caddy` コンテナへ `rag-mcp-net` を接続する案**
   - `rag-mcp-net` は `stacks/data-platform/compose.yaml` が作成するため、先に起動する `caddy` に接続すると起動順依存が増え、さらに `caddy` コンテナの再作成を伴う。既に存在する `proxy` へ `infra-rag-mcp` だけを追加する方が無停止リロードで済み起動順も壊さないため不採用。
2. **案 C：`mcp.home.example.com` に Authentik `forward_auth` を挟む案**
   - 非ブラウザの MCP クライアント（Orca ボット・CLI エージェント）では Authentik の 302 ログインリダイレクトを処理できない。Tailscale 閉域＋ネイティブ Bearer トークン＋`/mcp` 限定遮断で十分に保護できるため不採用。
3. **案 D：別立ての専用 MCP サーバーを Mac ローカルまたは `ubuntu-desktop` へ新規構築する案**
   - 既存 `infra-rag-mcp` の pgvector ハイブリッド検索・PII/秘密情報マスク・`rag_reader` 最小権限と重複し保守面を増やすだけになるため不採用。

## 検証結果（実測）

- コンテナ・ネットワーク：`infra-rag-mcp` `healthy`（`infra-dwh-net,proxy,rag-mcp-net`）、`caddy` 無停止リロード、`opencode` は `opencode-proxy,rag-mcp-net` 維持かつ `infra-dwh-postgres` / `zabbix-web` 名前解決不可（`BLOCKED`）を確認
- HTTPS セキュリティ検証（admin-laptop・Tailscale 経由）：
  - `POST https://mcp.home.example.com/mcp`（無認証／誤トークン）→ ともに `HTTP 401`
  - `GET https://mcp.home.example.com/health` および `/` → Caddy `abort`（`rc=92`）で遮断
  - 既存ルート回帰：`portal`（302）・`auth`（302）・`zabbix`（200）・`n8n`（302）すべて正常
- ブリッジ＆ボット連携 E2E：
  - `scripts/test_infra_rag_mcp_bridge.py` 4/4 合格、`scripts/validate_external_services.py`（`services=11, nhis=16, env_files=15, env_keys=93`）および単体テスト 8/8 合格
  - `~/.config/home-infra/infra-rag-mcp.env` 権限 `0600` 確認のうえ、`scripts/infra_rag_mcp_bridge.py` 経由で `initialize`・`tools/list`・全 3 ツール（`search_home_infra_knowledge`・`get_infra_governance_snapshot`・`get_vulnerability_delta_report`）の正常応答（`isError: False`）を確認
  - `orca bot tools add` で `インフラ管理ボット` へ `infra-rag` として登録確認済み

## 戻し方

1. `stacks/caddy/Caddyfile` の `@mcp` ブロックと `stacks/data-platform/compose.yaml` の `infra-rag-mcp` 側 `proxy` を削除し、`docker compose up -d --no-deps infra-rag-mcp` と `docker exec caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile` を実行する
2. 管理端末で `orca bot tools rm infra-rag` と `rm ~/.config/home-infra/infra-rag-mcp.env` を実行する

## 関連ファイル

- リバースプロキシ・Compose：[`stacks/caddy/Caddyfile`](../../stacks/caddy/Caddyfile)・[`stacks/data-platform/compose.yaml`](../../stacks/data-platform/compose.yaml)
- MCP サーバー：[`stacks/data-platform/rag_mcp/server.py`](../../stacks/data-platform/rag_mcp/server.py)
- ローカル stdio ブリッジ＆テスト：[`scripts/infra_rag_mcp_bridge.py`](../../scripts/infra_rag_mcp_bridge.py)・[`scripts/test_infra_rag_mcp_bridge.py`](../../scripts/test_infra_rag_mcp_bridge.py)
- 台帳・設計書・スキル：[`data/external-services.yaml`](../../data/external-services.yaml)・[`docs/data-platform-design.md`](../data-platform-design.md)・[`skills/home-infra-ops/references/host-and-stacks-ops.md`](../../skills/home-infra-ops/references/host-and-stacks-ops.md)
