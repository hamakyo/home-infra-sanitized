# ubuntu-desktop 実機運用・スタック・Ansible リファレンス

## 1. 事前承認と安全ガード

- `ubuntu-desktop` やルーター・Tailscale・Authentik・Zabbix 等の実環境を変更する操作は、**必ず事前に変更内容・影響範囲・戻し方を示して明示承認を取る**。
- 読み取り専用の調査（`health_check.yml`、`--check --diff`、`--dry-run`、ログ確認、`docker ps`）から始め、実測値を確認してから変更案を作る。
- 端末パッケージ・npm・Python の一括自動更新（`winget upgrade --all`、無指定 `brew upgrade`、`apt full-upgrade -y`、`npm audit fix --force` 等）は方針上禁止。対象を明示した個別更新のみ行う（ADR: `docs/decisions/0024-wf05-targeted-patch-command-policy.md`）。

## 2. 稼働スタックと主要エンドポイント（`ubuntu-desktop`）

Tailscale 閉域（Caddy ワイルドカード TLS `*.home.example.com`）：

| スタック | URL / 窓口 | 認証・ネットワーク補足 |
|---|---|---|
| `stacks/caddy/` | `*.home.example.com` | Cloudflare DNS-01・HSTS 等 5 ヘッダー・Tailscale バインド |
| `stacks/authentik/` | `https://auth.home.example.com` | IdP（Passkey パスワードレス＋MFA 強制） |
| `stacks/zabbix/` | `https://zabbix.home.example.com` | SAML SSO・Discord 通知（`actionid: 3`）＆n8n WF01（`actionid: 7`） |
| `stacks/netbox/` | `https://netbox.home.example.com` | OIDC SSO・Ansible 動的インベントリ RO ユーザー `ansible-ro` |
| `stacks/fleet/` | `https://fleet.home.example.com` | SAML SSO・端末 CVE / パッケージ収集 |
| `stacks/opencode/` | `https://opencode.home.example.com` | Authentik Forward Auth＋MFA・隔離網＋`rag-mcp-net` |
| `stacks/data-platform/` | `https://bi.home.example.com` / `https://mcp.home.example.com/mcp` | Grafana OIDC SSO・`infra_dwh`（pgvector）・`infra-rag-mcp`（`/mcp` のみ Tailscale＋Bearer 認証開放、`/health` 等は Caddy `abort`） |
| `stacks/n8n/` | `https://n8n.home.example.com` | Authentik Forward Auth・WF01〜WF05 稼働 |

LAN / 非 Web 系：

- `stacks/echo-dashboard/`：`http://192.168.50.4:8088/`（LAN `192.168.50.0/24` 限定・Tailscale 遮断）
- `stacks/fileserver/`：内蔵 SSD 50 GB ループバック `ext4` `/mnt/files`（Samba SMB3 `smb encrypt = required`・LAN＋Tailscale のみ）
- `stacks/backup/`：DB 7 本＋`.env`＋ホスト設定の B2 日次退避（`backup_phase1_db.py`）、`/mnt/files/important` B2 退避（`backup_fileserver.py`）、`/mnt/files/share` 1 日おきローカル `restic` 退避＆48h クリーンアップ（`cleanup_share.py`）、復元 CLI（`run_restic.py` / `restore_dr.py`）
- `stacks/repolica/`：GitHub → GitLab.com 日次 Git 複製（`run_repolica.py`・`private-sensitive-repo` 除外）

## 3. 定時ジョブ（`ansible/roles/backup_and_cron/templates/user.crontab.j2`）

| 時刻（JST） | スクリプト | 役割 |
|---|---|---|
| 毎日 `01:30` | `stacks/backup/backup_phase1_db.py` | DB・`.env`・ホスト設定 B2 退避（毎月 1 日 `04:30` に `--check`） |
| 毎日 `01:45` | `stacks/backup/backup_fileserver.py` | `/mnt/files/important` B2 退避（毎月 1 日 `04:45` に `--check`） |
| 毎日 `02:00` | `stacks/repolica/run_repolica.py` | GitHub → GitLab.com 複製 |
| 1 日おき `02:15` | `stacks/backup/cleanup_share.py` | `/mnt/files/share` ローカル `restic` 退避＆48h 経過削除（毎月 1 日 `02:50` に `--check`） |
| 毎日 `04:00` | `stacks/data-platform/run_pipeline.py` | `dlt`＋`dbt`＋RAG 増分同期・12 問評価 |
| 毎日 `08:00` | `stacks/opencode/jobs/daily_health.py` | OpenCode 日次ヘルス点検 |
| 毎週月 `09:00` | `stacks/opencode/jobs/weekly_inventory_cve.py` | 週次棚卸し・CVE 点検 |
| 毎週日 `21:00` | `stacks/opencode/jobs/weekly_github_patrol.py` | 週次 GitHub パトロール |
| 5 分毎（`1-59/5`） | `stacks/echo-dashboard/build_echo_status.py` | Echo Show 5 向け最小化 `status.json` 生成（`host_echo_dashboard_enabled: true` 時） |

補足：`home-infra-audit-monitor.timer`（systemd 5 分周期）で `auditd` ログを Zabbix Trapper へ送信。

## 4. Ansible 読み取り確認・差分チェック（管理端末から）

`ansible-core` を端末へ恒久導入せず `uvx` で実行する。平時は NetBox 動的インベントリ（`~/.config/home-infra/ansible-netbox.env` `chmod 600`）、NetBox 未稼働の DR 時は静的 `inventory/hosts.yml` を使う。

```bash
cd ansible

# 平時：NetBox 動的インベントリで読み取り専用ヘルスチェック
set -a && source ~/.config/home-infra/ansible-netbox.env && set +a
uvx --from ansible-core --with pytz ansible-playbook -i inventory/netbox.yml playbooks/health_check.yml

# 平時：差分確認のみ（変更なし）
uvx --from ansible-core --with pytz ansible-playbook -i inventory/netbox.yml site.yml --check --diff --ask-become-pass

# DR / オフライン：静的インベントリで構文＆ヘルスチェック
uvx --from ansible-core ansible-playbook site.yml --syntax-check
uvx --from ansible-core ansible-playbook playbooks/health_check.yml
```

## 5. 既存の Read-Only RAG MCP（`infra-rag-mcp`）

`stacks/data-platform/rag_mcp/server.py` は以下の Read-Only 3 ツールを提供する。Docker 内部網 `rag-mcp-net`（OpenCode・n8n）に加え、Caddy 経由で `https://mcp.home.example.com/mcp` のみ Tailscale 閉域＋Bearer 認証（`RAG_MCP_TOKEN`）で開放しており、管理端末からは `scripts/infra_rag_mcp_bridge.py`（`~/.config/home-infra/infra-rag-mcp.env` `chmod 600` 読込）経由で接続する。

- `search_home_infra_knowledge`：pgvector＋キーワード RRF ハイブリッド検索（秘密情報・PII マスク済み）
- `get_infra_governance_snapshot`：`infra_dwh` `mart.*` の最新統制 KPI 取得
- `get_vulnerability_delta_report`：Fleet CVE・KEV/EPSS・MTTR・Dependabot 差分取得

新規 MCP サーバーを別立てする前に、まず本スキルの手順参照または `infra-rag-mcp` の拡張で足りるかを検討する。
