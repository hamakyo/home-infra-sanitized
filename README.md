# home-infra-sanitized

自宅基盤（NAS・バックアップ・ネットワーク・常駐サービス・統制データ基盤・ワークフロー自動化）の設計書・決定記録（ADR）・構成図・IaC / Docker Compose スタックをまとめた公開リファレンス版リポジトリ。

> **Sanitized Public Edition**
> 本リポジトリは、実運用中の自宅インフラ構成を参考に設計・構成・運用手順を一般化した公開リファレンス版です。実環境の識別情報・秘密情報・個人情報の露出を避けるため、ドメイン・Tailscale IP・LAN サブネット・アカウント名・実機型番／シリアル・MAC アドレス・他プライベートリポジトリ名・定時実行時刻・実作業日時・実測スナップショット ID・ホスト監査ログ・個人台帳ポータルはサンプル値へ置換または除外しています。
> 公開前には [scripts/check_sanitized.py](scripts/check_sanitized.py)（テキスト・HTML・SVG・PNG メタデータ検査）および GitHub Actions（`gitleaks` 全履歴スキャン）による自動検査と手動レビューを実施していますが、実環境の完全な匿名化を絶対的に保証するものではありません。

運用の約束事は [AGENTS.md](AGENTS.md)。サニタイズ漏れ防止の自動検査は [scripts/check_sanitized.py](scripts/check_sanitized.py) および GitHub Actions（`gitleaks` 併用）で実行する。

## 全体像

データの流れは「端末 → NAS → クラウド」の一方向に寄せる。

- 正本は GitHub の各データセット用別リポジトリ。NAS はそのローカルミラーを持つ
- macOS 端末の世代バックアップは Time Machine で NAS へ
- NAS にしかないデータ（写真、書類、メディアの原本）は `restic` でクライアント側暗号化して Backblaze B2（Object Lock 14 日 Governance）へ
- サーバー／NAS 上の Docker に監視・ID 基盤・CMDB・データ基盤・ワークフロー自動化・隔離 AI エージェントを常駐させる

## ドキュメント

- [自宅デバイスの構成（サンプル）](docs/devices.md) — 状態： 運用中（サニタイズ済みサンプル構成）
- [自宅ネットワークの構成（サンプル）](docs/network.md) — 状態： 運用中（二重 NAT ＋ Tailscale 閉域 ACL 最小権限・架空サブネット構成）
- [自宅基盤の目標構想（Yamaha 3台体制＋バックアップ）](docs/target-architecture.md) — 状態： 設計（目標構想・未構築）
- [バックアップ体制の設計](docs/backup-design.md) — 状態： 構築済み（管理基盤 DB 7 本＋`.env` 一式＋ホスト設定＋暫定ファイルサーバー重要データの B2 日次退避［Object Lock 14 日 Governance・Lifecycle 15 日・`KEEP_DAILY=14`］＋Git 日次複製・Zabbix 監視・復元訓練済み／本番 NAS 連携は未構築）
- [障害復旧手順書（Disaster Recovery Runbook）](docs/disaster-recovery.md) — 状態： 構築済み（別 Ubuntu 24.04 マシンへの完全復旧手順・`restore_dr.py` 実機 `verify` 検証済み）
- [監視基盤の設計（Zabbix）](docs/monitoring-design.md) — 状態： 構築済み（Zabbix 8.0 LTS・Discord 通知＋n8n WF01 AI トリアージ直結・SAML SSO 稼働中）
- [デバイス管理の設計（Fleet・NetBox・Ansible）](docs/device-management-design.md) — 状態： 構築済み（NetBox v4.7・Fleet Free v4.95.0・Jamf Now 無料枠・Ansible ホスト構成管理稼働中）
- [ID・秘密情報管理の設計（Authentik + 1Password）](docs/identity-design.md) — 状態： 構築済み（Authentik 2026.8.5・全 Web 窓口 SSO / Forward Auth＋Passkey パスワードレス＆MFA 強制・Break-glass 疎通完了）
- [外部 SaaS・NHI（Non-Human Identity）管理の設計](docs/external-services-design.md) — 状態： 構築済み（`data/external-services.yaml` 公開サンプル台帳と検証スクリプト `validate_external_services.py` 整備済み）
- [Echo Show 5 自宅基盤監視＋時計ダッシュボードの設計](docs/echo-dashboard-design.md) — 状態： 運用中（LAN 限定独立コンテナ `echo-dashboard`＋最小化 JSON 配信）
- [隔離 AI エージェント実行基盤の設計（OpenCode）](docs/agent-runtime-design.md) — 状態： 構築済み（Step 1〜5 完了：OpenCode 1.19.6 隔離コンテナ・Authentik Forward Auth＋MFA・RAG MCP 連携・定時ジョブ 3 本稼働中）
- [自宅インフラ 統制・可視化データ基盤の設計（Infra Data & AI Hub）](docs/data-platform-design.md) — 状態： 構築済み（Step 1〜Step 7 完了：CISA KEV/FIRST EPSS・CVE MTTR・Dependabot 統合・Grafana 9 画面 108 パネル・dbt 37 モデル 112 テスト・n8n WF01〜WF05・`infra-rag-mcp` Tailscale 閉域開放稼働中）
- [暫定ファイルサーバーの構成（内蔵 SSD 50 GB ループバック）](docs/fileserver.md) — 状態： 運用中（内蔵 SSD 上限 50 GB ループバック `ext4`・Samba SMB3 暗号化強制・重要データ B2 日次退避・`share` 1 日おきローカル `restic` 退避＆48h クリーンアップ稼働中）
- [25U ラック・Proxmox VE 検証機移設計画](docs/rack-and-proxmox-plan.md) — 状態： 設計（正面 25U 実装＋電源・配線複合図付き・未購入／未構築）
- [データの置き場所の方針（YAML から DB へ）](docs/database-policy.md) — 状態： 方針（移行は未実施）

## 決定の記録（ADR）

採用した案だけでなく、落とした案とその理由を連番で残している。

- [ADR-0033 手元の ELEGOO UNO R3 と DHT11 を ubuntu-desktop へ USB 直結し Zabbix Trapper 室内温湿度監視を導入した](docs/decisions/0033-arduino-dht11-zabbix-env-sensor.md)
- [ADR-0032 25U ラックに新メイン 5U ゲーミング PC を同居させ CP750PFCLCD JP を左側面下・横置きで維持する](docs/decisions/0032-rack-25u-5u-gaming-and-horizontal-ups.md)
- [ADR-0031 既存 infra-rag-mcp を Tailscale 閉域の /mcp 限定で開放し 0600 env 読込のローカル stdio ブリッジ経由でボット連携した](docs/decisions/0031-infra-rag-mcp-tailscale-exposure.md)
- [ADR-0030 GitHub Actions に秘密情報不要のオフライン CI 品質ゲートを導入した](docs/decisions/0030-github-actions-ci-quality-gate.md)
- [ADR-0029 home-infra の肥大化対策としてリポジトリ専用スキル home-infra-ops を先に整備し新規 MCP の別立ては見送った](docs/decisions/0029-home-infra-ops-skill.md)
- [ADR-0028 25U ラック（4POSTRACK25U）向け Proxmox 検証機に既存 workstation-01 の 4U ラックマウント流用を選んだ](docs/decisions/0028-rack-25u-and-workstation-proxmox-migration.md)
- [ADR-0027 ファイルサーバー share の 1 日おきクリーンアップにローカル restic 退避→削除方式（案 A）を選んだ](docs/decisions/0027-fileserver-share-local-restic-cleanup.md)
- [ADR-0026 外部 SaaS・NHI 台帳を GitHub YAML 正本で 2 層分離管理し専用ツール追加を見送った](docs/decisions/0026-external-services-and-nhi-inventory.md)
- [ADR-0025 infra_dwh に無料 CISA KEV・FIRST EPSS 日次取込と CVE 解消日・MTTR マートを追加した](docs/decisions/0025-dwh-kev-epss-and-cve-mttr.md)
- [ADR-0024 端末ソフト・npm・Python の一括自動更新を行わず n8n WF05 の推奨コマンドを個別更新へ限定した](docs/decisions/0024-wf05-targeted-patch-command-policy.md)
- [ADR-0023 ubuntu-desktop のホスト監査ログ監視に最小構成の auditd＋Zabbix 連携を選び fail2ban は不採用とした](docs/decisions/0023-host-audit-auditd-zabbix.md)
- [ADR-0022 GitHub Dependabot アラートを infra_dwh と n8n WF05（CRITICAL/HIGH 差分）へ統合した](docs/decisions/0022-github-dependabot-dwh-and-wf05.md)
- [ADR-0021 n8n に WF05（新規高リスク CVE 差分検知とパッチ手順自動起票）を追加した](docs/decisions/0021-n8n-wf05-cve-delta-patch-triage.md)
- [ADR-0020 n8n に WF03（Authentik リアルタイム監査）と WF04（復旧後ポストモーテム自動生成）を追加した](docs/decisions/0020-n8n-wf03-authentik-audit-and-wf04-postmortem.md)
- [ADR-0019 Zabbix 実アラートと n8n WF01 の実接続および GitHub Issue 自動連携](docs/decisions/0019-zabbix-n8n-wf01-github-incident-sync.md)
- [ADR-0018 既設ホームルーターの無線・DHCP・セキュリティ最適化](docs/decisions/0018-home-router-optimization.md)
- [ADR-0017 ubuntu-desktop の vm.swappiness 調整と Zabbix スワップ警告しきい値見直し](docs/decisions/0017-ubuntu-desktop-swap-tuning-and-zabbix-threshold.md)
- [ADR-0016 Echo Show 5 常時表示ダッシュボードに独立 LAN 専用コンテナ＋最小化 JSON 配信を選んだ](docs/decisions/0016-echo-show-5-lan-dashboard.md)
- [ADR-0015 workstation-01 の Zabbix ICMP Ping トリガーをホスト単位で無効化した](docs/decisions/0015-disable-workstation-icmp-triggers.md)
- [ADR-0014 自宅基盤の UPS 候補に CyberPower CP750PFCLCD JP を選んだ](docs/decisions/0014-ups-cyberpower-cp750pfclcd-jp.md)
- [ADR-0013 暫定ファイルサーバーを外付け USB SSD から内蔵 SSD の 50 GB ループバック ext4 へ切り替えた](docs/decisions/0013-fileserver-internal-ssd-loopback.md)
- [ADR-0012 Step 3 のワークフロー自動化基盤に n8n（Authentik Forward Auth ＋ ROI 計測連携）を選んだ](docs/decisions/0012-workflow-automation-n8n.md)
- [ADR-0011 Step 2 のガバナンス付き RAG 基盤に既存 pgvector・さくらの AI Engine 無料枠・Read-Only MCP Gateway を選んだ](docs/decisions/0011-rag-pipeline-pgvector-sakura-mcp.md)
- [ADR-0010 自宅インフラ 統制・可視化データ基盤の Step 1 スタックに PostgreSQL (pgvector)・dlt・dbt-core・Grafana OSS を選んだ](docs/decisions/0010-data-platform-infra-stack.md)
- [ADR-0009 Apple MDM は Apple Business なしの Jamf Now 無料枠で最小運用に留める](docs/decisions/0009-apple-mdm-jamf-now-scope.md)
- [ADR-0008 隔離された常駐 AI エージェントのランタイムに opencode serve / opencode run を選んだ](docs/decisions/0008-agent-runtime-opencode.md)
- [ADR-0007 自宅基盤のリバースプロキシと HTTPS 終端に Caddy と *.home.example.com を選んだ](docs/decisions/0007-reverse-proxy-caddy-wildcard-tls.md)
- [ADR-0006 自宅基盤の ID・秘密情報管理に Authentik と 1Password を選んだ](docs/decisions/0006-identity-authentik-1password.md)
- [ADR-0005 自宅基盤のデバイス管理に Fleet（FleetDM）・NetBox・Ansible を選んだ](docs/decisions/0005-device-management-fleet-netbox.md)
- [ADR-0004 自宅基盤の監視ツールに Zabbix を選んだ](docs/decisions/0004-monitoring-zabbix.md)
- [ADR-0003 自宅ネットワーク刷新の候補に Yamaha（RTX830・SWX2210-8G・WLX222）を選んだ](docs/decisions/0003-network-yamaha-stack.md)
- [ADR-0002 NAS に UGREEN NASync DXP4800 Plus を選んだ](docs/decisions/0002-nas-ugreen-dxp4800-plus.md)
- [ADR-0001 クラウド側の置き先に Backblaze B2 を選んだ](docs/decisions/0001-cloud-backup-backblaze-b2.md)

## 構成サマリ

- **端末・ネットワーク**：PC 3 台・iOS 端末・IoT 機器・上流ルーター配下の二重 NAT 構成＋Tailscale 閉域メッシュ（最小権限 ACL・ノードタグ分離：[docs/devices.md](docs/devices.md)・[docs/network.md](docs/network.md)）
- **Phase 1 管理基盤（Docker・権限最小化済み）**：**Caddy**（`*.home.example.com` ワイルドカード TLS・セキュリティヘッダ・Tailscale 限定）、**Zabbix 8.0 LTS**（3 ページ統合ダッシュボード・`auditd` ホスト監査ログ監視・Discord 通知＋n8n WF01 直結・SAML SSO）、**NetBox v4.7**（CMDB/IPAM・OIDC SSO）、**Fleet Free v4.95.0**（PC 3 台登録・SAML SSO）、**Authentik 2026.8.5**（全 Web 窓口 SSO / Forward Auth＋Passkey パスワードレス＆MFA 強制・Break-glass 疎通完了）、**OpenCode 1.19.6**（5 層隔離コンテナ・Authentik Forward Auth＋MFA・RAG MCP 連携・定時ジョブ 3 本）
- **Infra 統制・可視化データ基盤＆自動化（Step 1〜Step 7）**：`infra-dwh-postgres`（`pgvector/pgvector:0.8.7-pg17-trixie`）・`infra-dwh-grafana`（`grafana/grafana-oss:12.4.3`・Authentik OIDC SSO・Provisioning 9 ダッシュボード計 108 パネル・UI 直接保存＋Git 書戻し対応）・Read-Only RAG MCP サーバー `infra-rag-mcp`（知識検索・統制 KPI・Fleet/Dependabot/KEV/EPSS/MTTR 差分ツール、`https://mcp.home.example.com/mcp` 限定の Tailscale 閉域開放＋`scripts/infra_rag_mcp_bridge.py` 経由接続対応）・`n8n 2.48.7`（`WF01`〜`WF05`・個別更新限定方針・ROI 定量計測）。毎朝 `04:00 JST`（サンプル設定）に非定常駐 `infra-dwh-pipeline`（`dlt`＋`dbt-core` 37 モデル 112 テスト＋RAG 増分同期・12 問評価）を実行
- **室内環境センサー＋物理ステータス盤**：`stacks/env-sensor/`（`ELEGOO UNO R3`＋`DHT11`＋`LCD1602` 3 ページ切替＋`RGB LED` 夜間 `00:00〜06:00 JST` 消灯/減光・5 分 cron で Zabbix Trapper・`infra_dwh` 同時送信・Grafana 9 本目 10 パネル可視化）
- **LAN 限定監視ダッシュボード**：`stacks/echo-dashboard/`（独立 `caddy:2-alpine` 読取専用コンテナ・LAN サブネット限定・最小化 JSON 配信）
- **バックアップ・DR・CI 品質ゲート**：管理基盤 DB 7 本＋全スタック `.env` 一式＋ホスト設定＋暫定ファイルサーバー重要データを `restic` で Backblaze B2（Object Lock 14 日 Governance）へ暗号化日次退避（Zabbix Trapper 監視・復元訓練済み）＋ `/mnt/files/share` の 1 日おきローカル `restic` 退避＆48h クリーンアップ ＋ GitHub → GitLab 日次複製・ref 検証 ＋ [ansible/](ansible/)（NetBox 動的インベントリ＆DR 静的インベントリ）＋ [stacks/backup/restore_dr.py](stacks/backup/restore_dr.py) ＋ 秘密情報不要のオフライン CI（[.github/workflows/ci.yml](.github/workflows/ci.yml)）
- **外部 SaaS・NHI 台帳＆エージェントスキル**：[data/external-services.yaml](data/external-services.yaml)（秘密値非保持・`scripts/validate_external_services.py` 検証）とリポジトリ専用スキル [skills/home-infra-ops/](skills/home-infra-ops/) を整備済み
- **Apple MDM 最小運用**：Jamf Now 無料枠（Apple Business なし・OS 別ブループリント分離・FileVault 個人復旧キー退避）
- **導入予定（未購入）**：UPS（CyberPower `CP750PFCLCD JP`）、本番 NAS（UGREEN NASync DXP4800 Plus + WD Red Plus 8TB ×4）、ネットワーク刷新候補（Yamaha RTX830・SWX2210-8G・WLX222）、25U ラック（StarTech `4POSTRACK25U`）＋ 4U ケース（SilverStone `RM41-506`＋`RMS06-22`）

## スタック・ジョブ定義

- [.github/workflows/ci.yml](.github/workflows/ci.yml)・[.github/workflows/sanitization-check.yml](.github/workflows/sanitization-check.yml) — オフライン CI 品質ゲート（`.env` 混入防止・`validate_external_services.py`・Python 構文＆全単体テスト・Compose 検証・Ansible 構文検証）およびサニタイズ＆`gitleaks` 検査
- [skills/home-infra-ops/](skills/home-infra-ops/) — 本 repo 専用のエージェント作業スキル（`SKILL.md`＋`references/` 3 本の公開リファレンス版）
- [data/](data/)・[scripts/](scripts/) — 外部 SaaS・NHI・`.env` キー構造の公開サンプル台帳（`data/external-services.yaml`）、スキーマ検証（`scripts/validate_external_services.py`）、管理端末向け Read-Only MCP stdio ブリッジ（`scripts/infra_rag_mcp_bridge.py`）、サニタイズ検査（`scripts/check_sanitized.py`）
- [ansible/](ansible/) — Ubuntu ホスト構築・ハードニング（`auditd`・`vm.swappiness`・NIC チューニング・SMB3 暗号化強制）・Docker・Zabbix Agent・restic/cron・全スタック起動順・NetBox v4.7 動的インベントリ連携の Ansible IaC
- [stacks/caddy/](stacks/caddy/) — リバースプロキシ・`*.home.example.com` ワイルドカード TLS（Cloudflare DNS-01）・セキュリティヘッダ
- [stacks/zabbix/](stacks/zabbix/) — Zabbix 8.0 LTS + PostgreSQL 16 監視基盤（バックアップ監視・n8n WF01 Webhook 直結スクリプト含む）
- [stacks/netbox/](stacks/netbox/) — NetBox v4.7 + PostgreSQL 18 + Valkey 9.1 機器・IP 台帳
- [stacks/fleet/](stacks/fleet/) — Fleet Free v4.95.0 + MySQL 8.4 + Redis 7 端末管理・CVE 検知
- [stacks/authentik/](stacks/authentik/) — Authentik 2026.8.5 + PostgreSQL 16 IdP・SSO 基盤（Passkey パスワードレス対応）
- [stacks/opencode/](stacks/opencode/) — OpenCode 1.19.6 隔離 AI エージェント実行基盤（非 root・`read_only`・Authentik Forward Auth・Read-Only RAG MCP 連携）
- [stacks/backup/](stacks/backup/) — 管理基盤 DB 7 本・`.env` 一式・ホスト設定 ＆ 暫定ファイルサーバー重要データ → `restic` → Backblaze B2（Object Lock 14 日）日次暗号化バックアップ・DR 自動復元（`restore_dr.py`）・Zabbix Trapper 連携
- [stacks/repolica/](stacks/repolica/) — GitHub → GitLab 日次 Git リポジトリ複製・ref 検証・Zabbix Trapper 連携
- [stacks/data-platform/](stacks/data-platform/) — Infra 統制・可視化データ基盤 Step 1〜7＋Dependabot＋室内環境（PostgreSQL 17 `pgvector`・`dlt`＋`dbt-core` 37 モデル 112 テスト・ガバナンス付き RAG・Grafana OSS `12.4.3` 9 画面 108 パネル・Read-Only MCP Gateway `infra-rag-mcp`）
- [stacks/env-sensor/](stacks/env-sensor/) — `ELEGOO UNO R3 + DHT11 + LCD1602 + RGB LED` USB 直結の室内温湿度監視＋物理ステータス盤スタック（LCD 3 ページ切替・RGB LED 夜間 `00:00〜06:00 JST` 消灯/減光＋EEPROM 永続化・5 分 cron Zabbix Trapper＋`infra_dwh` 同時送信＋ホスト状態 `SYNC`・Grafana 10 パネル可視化）
- [stacks/n8n/](stacks/n8n/) — `n8n 2.48.7` ワークフロー自動化基盤（Authentik Forward Auth・専用 DB `n8n_app`・`WF01`〜`WF05`・Authentik 監査＆GitHub Issue 連携スクリプト含む）
- [stacks/fileserver/](stacks/fileserver/) — `ubuntu-desktop` 暫定ファイルサーバー（内蔵 SSD 50 GB ループバック `ext4`・Samba SMB3 暗号化強制・Avahi・UFW）
- [stacks/echo-dashboard/](stacks/echo-dashboard/) — Echo Show 5 向け LAN 限定常時表示監視ダッシュボード（独立読取専用コンテナ＋最小化 JSON 同期）
- [scripts/check_sanitized.py](scripts/check_sanitized.py) — 個人情報・実環境識別子・MAC アドレス・実作業日時・PNG メタデータ・秘密情報の混入を検出するサニタイズ検査スクリプト
