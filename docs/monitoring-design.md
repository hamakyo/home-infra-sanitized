# 監視基盤の設計（Zabbix）

状態： 構築済み（Phase 1：`ubuntu-desktop` で Zabbix 8.0 LTS + PostgreSQL 16・Discord 通知・Authentik SAML SSO 稼働中）

自宅基盤（ネットワーク機器・端末・NAS・バックアップジョブ・外部環境）の常時監視設計。ツール選定の経緯は [自宅基盤の監視ツールに Zabbix を選んだ](decisions/0004-monitoring-zabbix.md) を参照。

※ 現況（稼働中）は [自宅デバイスの現況](devices.md) と [自宅ネットワークの現況](network.md) を参照。設計と現況を混同しないこと。

## 構成図

![監視基盤の構成（Phase 1 稼働中）：既設ルーター・将来 Yamaha・スマート電球（IoT） ×3 を ICMP / 将来 SNMP で、PC 3台・将来 NAS と restic/同期ジョブを Zabbix Agent 2 / ICMP で、外部 VM（remote-vm-01） を Tailscale 経由で ubuntu-desktop 上の Zabbix 8.0 LTS へ集約。Zabbix Web（Caddy TLS / SAML SSO）と PostgreSQL 16 を Docker 上で稼働させ、警告以上を Discord Webhook へ通知、将来 pg_dump を restic で Backblaze B2 へ退避](diagrams/monitoring.png)

- 自己完結 HTML：[diagrams/monitoring.html](diagrams/monitoring.html)（`caru-ini/stack-diagram` で生成）

## 構成方針

- **コンポーネント**：`Zabbix Server`、`Zabbix Web`、`Zabbix Agent 2`、`PostgreSQL` を Docker Compose で管理する
- **DB 方針との整合**：[データの置き場所の方針](database-policy.md) に沿ってバックエンド DB には PostgreSQL を採用し、`pg_dump` による論理バックアップの出口を確保する
- **構成管理と秘密情報の分離**：Docker Compose 定義・テンプレート設定・運用手順は git で管理し、Web 管理パスワード・PostgreSQL パスワード・SNMP コミュニティ名 / 認証情報・通知用 Webhook URL は git へ書かず保管場所のみ記録する

## 監視対象と収集方式

| 対象 | 区分 | 収集方式 | 主に見る項目 |
| --- | --- | --- | --- |
| Yamaha `RTX830` / `SWX2210-8G` / `WLX222` | 将来導入 | SNMP + syslog（必要に応じて） | 死活、インターフェーストラフィック・リンクダウン、CPU / メモリ、稼働時間 |
| 既設ホームルーター | 現行（暫定） | ICMP Ping | 死活・応答遅延（Yamaha 導入までのつなぎ） |
| `workstation-01`（Windows）/ `macOS ノート PC`（macOS）/ ローカル Linux デスクトップ（Ubuntu Desktop LTS） | 現行 | Zabbix Agent 2 | 死活、CPU / メモリ / ディスク空き容量、プロセス・サービス状態 |
| `UGREEN NASync DXP4800 Plus` | 将来導入 | Zabbix Agent 2 | OS リソース、Docker コンテナ稼働、RAID 状態、HDD SMART 異常 |
| `スマート電球（IoT）` ×3 | 現行 | ICMP Ping | ネットワーク到達・死活 |
| `restic` 日次バックアップ / GitHub nightly pull | 現行（Phase 1 DB 稼働中）／将来（NAS） | Zabbix Trapper / Sender | ジョブ終了コード、最終成功時刻（28h 未実行検知）、所要時間、ダンプ容量 |
| `remote-vm-01`（外部 VM）（`100.64.0.20`） | 現行（外部） | Tailscale 経由（Agent 2 / ICMP） | 死活、リソース、別リポジトリ（外部 VM バックアップ） 稼働状況 |
| `ELEGOO UNO R3 + DHT11 + LCD1602 + RGB LED`（`ubuntu-desktop` USB 直結） | 現行（室内環境） | USB シリアル → Zabbix Trapper / Sender（5 分 cron）＋本体 LCD1602 / RGB LED | 室内温度（`°C`）・相対湿度（`%`）・センサー読取状態・異常/無応答検知・本体液晶ローカル表示＋障害灯 |

## 配置と段階導入

NAS や Yamaha 機器の購入を待たず、手元の環境から段階的に立ち上げる。

1. **Phase 1（先行検証：ローカル Linux デスクトップ）— 稼働中**
   - `ubuntu-desktop` 上の Docker Compose（[stacks/zabbix/](../stacks/zabbix/)）で **Zabbix 8.0 LTS + PostgreSQL 16** を立ち上げ、Caddy（`https://zabbix.home.example.com`、Tailscale 閉域）配下で公開済み。Authentik との **SAML 2.0 SSO 連携**まで完了（ローカル `Admin` を Break-glass として保持）
   - `ubuntu-desktop` 本体にネイティブ `zabbix-agent2` を導入し、**Linux OS・Docker 全コンテナ・240 GB SSD の SMART** を監視中（に `Zabbix server` ホスト側の重複 `Linux by Zabbix agent` テンプレートを解除し、`Zabbix server health` のみに整理して OS 二重通知を解消済み）。また `ubuntu-desktop` のスワップ空き警告しきい値をホストマクロ `{$SWAP.PFREE.MIN.WARN}=20` へ調整済み（[ubuntu-desktop の vm.swappiness 調整と Zabbix スワップ警告しきい値見直し](decisions/0017-ubuntu-desktop-swap-tuning-and-zabbix-threshold.md)）
   - `既設ホームルーター`（`192.168.50.1`）・`macOS ノート PC`（`100.64.0.30`）・`workstation-01`（`100.64.0.40`）を ICMP Ping で監視中（クライアント PC の詳細棚卸し・監査は稼働中の Fleet Free に委ねる方針）。なお `workstation-01` はスリープ・電源断による未解決障害ノイズ（Zabbix UI・統合ポータル・Grafana・OpenCode 日次レポート）を止めるため、に ICMP Ping トリガー 3 本をホスト単位で無効化しアイテム収集（稼働履歴）のみ維持する運用へ切り替えた（[workstation-01 の Zabbix ICMP Ping トリガーをホスト単位で無効化した](decisions/0015-disable-workstation-icmp-triggers.md)）
   - アラート通知は **Discord（Webhook）** と **n8n WF01 AI トリアージ（Webhook）** の 2 系統を分離運用している（深刻度：**警告以上**・`Home/PC` 除外）。既存アクション `Report problems to Zabbix administrators`（`actionid: 3`）を `Discord`（`mediatypeid: 71`）へ明示固定して決定論的フォールバックを保ちつつ、に専用アクション `n8n WF01 AI Triage & GitHub Issue`（`actionid: 7`・`n8n WF01 Triage` `mediatypeid: 105`・[stacks/zabbix/configure_n8n_triage.py](../stacks/zabbix/configure_n8n_triage.py)）を接続し、発生・復旧イベントを `WF01`（RAG＋AI 一次トリアージ＋GitHub Issue 連携）へ自動配送している（[決定記録](decisions/0019-zabbix-n8n-wf01-github-incident-sync.md)）
   - **Phase 1 DB バックアップ監視（稼働中）**：[stacks/zabbix/configure_backup_monitoring.py](../stacks/zabbix/configure_backup_monitoring.py) で `ubuntu-desktop`（`Home/Server`）に Zabbix Trapper 5アイテム（`backup.phase1_db.status` / `last_success` / `duration_sec` / `dump_bytes` / `message`）と 2トリガー（失敗＝軽度の障害、28時間未成功＝警告）を登録済み。[stacks/backup/backup_phase1_db.py](../stacks/backup/backup_phase1_db.py) から `zabbix_sender` 経由で毎回送信し、異常時は Discord へ通知する
   - **ホスト監査ログ監視（`auditd`・稼働中）**：[stacks/zabbix/configure_audit_monitoring.py](../stacks/zabbix/configure_audit_monitoring.py) で `ubuntu-desktop` に Zabbix Trapper 5 アイテム（`audit.service.active` / `audit.events.critical` / `audit.events.sudo` / `audit.events.total` / `audit.events.summary`）と 3 トリガー（`auditd` 停止＝軽度、高リスク改ざん/昇格＝重度、15 分以内 `sudo` 10 回以上＝警告）を登録済み。最小ルール（`.env`・`hosts.yml`・SSH・`sudoers`・特権コマンド、`-p wa` 限定・`fail2ban` 不採用）と 5 分周期タイマー（`home-infra-audit-monitor.timer` → [stacks/zabbix/audit_to_zabbix.py](../stacks/zabbix/audit_to_zabbix.py)）を Ansible `base_hardening` へ組み込み済み（[決定記録](decisions/0023-host-audit-auditd-zabbix.md)）
   - **統合ダッシュボード（`Home Infra Overview`・稼働中）**：[stacks/zabbix/configure_dashboard.py](../stacks/zabbix/configure_dashboard.py) で既定ダッシュボード（`dashboardid=1`）を 3 ページ構成（`Overview`・`Server & Docker`・`Network, Backup & Security`）へ再設計済み。`auto_start=0` で自動ページ切替を抑止し、`Home Infra Service State`（Active/Down）と `Home Infra Backup Result`（OK/Failed）の値マップを付与して視認性を高めている
   - **室内温湿度監視＋物理ステータス盤（Arduino UNO R3 + DHT11 + LCD1602 + RGB LED・稼働中）**：[stacks/env-sensor/configure_env_monitoring.py](../stacks/env-sensor/configure_env_monitoring.py) で `ubuntu-desktop` に Zabbix Trapper 4 アイテム（`env.room.temperature_c` / `env.room.humidity_pct` / `env.sensor.status` / `env.sensor.message`）と 4 トリガー（`>= 32°C` 15 分＝警告、`>= 36°C` 10 分＝軽度、湿度 `>= 80%` 30 分＝警告、読取エラー／30 分無応答＝警告）を登録済み。5 分 cron（サンプル設定：`*/5 * * * *` → [stacks/env-sensor/env_to_zabbix.py](../stacks/env-sensor/env_to_zabbix.py)）で USB シリアル（`/dev/serial/by-id/usb-Arduino*`）から中央値を取得・送信しつつ、LCD 3 ページ同期および夜間 LED 制御（`00:00〜06:00 JST`）を行う（[ADR-0033](decisions/0033-arduino-dht11-zabbix-env-sensor.md)）
   - 残り：`スマート電球（IoT）` ×3（ルーター側で IP 予約後に ICMP 追加）、`remote-vm-01`（外部 VM） の監視追加
2. **Phase 2（本番集約：NAS 導入後）**
   - `DXP4800 Plus` 購入後、Zabbix コンテナ群を NAS 上の Docker へ移設・集約する
   - NAS 自身の RAID / SMART / Docker 監視、および `restic`・GitHub nightly pull のジョブ成否通知（Zabbix Trapper）を組み込む
   - PostgreSQL の `pg_dump` を日次で取り、`restic` → Backblaze B2 のバックアップ対象へ加える
3. **Phase 3（ネットワーク監視拡張：Yamaha 3台体制導入後）**
   - `RTX830`・`SWX2210-8G`・`WLX222` の導入に合わせて SNMP 監視を有効化し、ポートトラフィック・リンクダウン・VLAN 稼働を監視する

## 守り・バックアップ・相互監視

- **設定と履歴の退避**：PostgreSQL を `pg_dump` で論理ダンプし、NAS 上の他データと一緒に `restic` でクライアント側暗号化して Backblaze B2 へ退避する（[バックアップ体制の設計](backup-design.md) と一体運用）
- **監視基盤自身の停止検知**：Zabbix を載せるホスト（Phase 1 の Ubuntu、Phase 2 の NAS）自体が停止すると Zabbix からのアラートも届かない。別拠点である `remote-vm-01`（外部 VM） 等からの軽量な外形・死活チェックによる相互監視を将来検討する
- **秘密情報の扱い**：パスワード・SNMP 認証情報・Discord Webhook URL はリポジトリへコミットせず、当面はホストの `chmod 600 .env` や Zabbix DB 内で管理する（1Password 導入は一旦保留。詳細は [ID・秘密情報管理の設計](identity-design.md)）

## 未決事項

- **SNMP バージョン**：Yamaha 導入時に SNMPv2c（LAN 内部限定）とするか SNMPv3（認証・暗号化あり）とするか
- **データ保持期間**：History / Trends の保持日数（PostgreSQL 容量と学習目的のバランスを見て調整）
