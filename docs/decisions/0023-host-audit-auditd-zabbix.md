# ubuntu-desktop のホスト監査ログ監視に最小構成の auditd＋Zabbix 連携を選び fail2ban は不採用とした

日付： サンプル時点
状態： 稼働中（実機導入・Zabbix Trapper 5 項目受信・誤発報 0 件確認済み／Issue #12 完了）

## 決定

`ubuntu-desktop` の侵害・権限昇格・秘密ファイル改ざんを低負荷かつ低ノイズで早期検知するため、**Linux 標準 `auditd` の最小ルール＋5 分周期 Zabbix Trapper 連携**を採用し、**`fail2ban` は導入しない**と判断した。

1. **`auditd` 最小ルール（`/etc/audit/rules.d/99-home-infra.rules`）**
   - バッファは `-b 2048`・障害時 `-f 1`（`printk` のみ・カーネルパニックなし）で省メモリ運用する
   - **書込・属性変更（`-p wa`）のみ監視**し、定時ジョブの読取（`r`）による誤報を構造的に排除する：
     - 各スタック `.env`（12 ファイル：`key=home_infra_env`）
     - `~/.config/gh/hosts.yml`（`key=gh_auth_write`）
     - `/etc/ssh/sshd_config`・`/etc/ssh/sshd_config.d/`（`key=ssh_config`）・`~/.ssh/authorized_keys`（`key=ssh_auth_keys`）
     - `/etc/sudoers`・`/etc/sudoers.d/`（`key=sudoers_change`）・`/etc/passwd`・`/etc/group`・`/etc/shadow`（`key=identity_files`）
   - **特権コマンド実行監視（`auid>=1000`）**：
     - `/usr/bin/sudo`（`key=sudo_exec`）
     - `/usr/bin/su`・`/usr/bin/passwd`・`/usr/sbin/usermod`（`key=priv_esc`）
2. **Zabbix・Discord・`WF01` 連携（[audit_to_zabbix.py](../../stacks/zabbix/audit_to_zabbix.py) / [configure_audit_monitoring.py](../../stacks/zabbix/configure_audit_monitoring.py)）**
   - 5 分周期の `systemd` タイマー（`home-infra-audit-monitor.timer`）で `/var/log/audit/audit.log` を inode＋バイトオフセット管理で増分読取し、コマンド引数やファイル中身を一切出さずキー別件数のみ `zabbix_sender` へ送信する（初回実行時は履歴を再生せず末尾シーク、ローテーション時は先頭から読取）
   - Zabbix Trapper 5 アイテム（`audit.service.active`・`audit.events.critical`・`audit.events.sudo`・`audit.events.total`・`audit.events.summary`）と 3 トリガーを登録：
     - `auditd` 停止（`Average` → Discord＋`WF01`＋`WF04`）
     - 高リスク監査イベント 1 件以上（`High` → 即時 Discord＋`WF01` AI トリアージ＋GitHub Issue 起票）
     - 15 分以内の `sudo` 実行 10 回以上（`Warning` → 通常の単発 `sudo` では鳴らさず異常バーストのみ検知）
3. **IaC・バックアップ統合**
   - Ansible `base_hardening` ロールへ `auditd` 導入・ルール配備・`home-infra-audit-monitor.{service,timer}` を追加
   - `/etc/audit/rules.d/` は `root` 専用権限（非 root の `backup_phase1_db.py` から読取不可）かつ秘密値を含まないため、`HOST_ETC_FILES` からは除外し Git（Ansible テンプレートと導入スクリプト）を正本として管理する（`backup_phase1_db.py` 側も `PermissionError` 耐性を追加済み）
   - 実機適用用ワンコマンドスクリプト [stacks/zabbix/install_audit_monitoring.sh](../../stacks/zabbix/install_audit_monitoring.sh) を整備

## 理由

- **侵害の核心だけを低コストで捕捉**：`.env`・`gh` 認証・SSH 鍵・`sudoers`・特権昇格への書込/実行は平時ほぼゼロのため、検知＝即調査すべき高シグナルになる
- **既存の Zabbix＋`WF01` 経路へそのまま乗る**：高リスク検知時は追加の通知基盤を増やさず既存の Discord 通知・n8n `WF01` AI トリアージ・GitHub Issue 起票へ自動的に流れる

## 落とした案

- **`fail2ban` の導入**：`ubuntu-desktop` は二重 NAT 配下でインターネット直公開がなく、UFW で SSH を `tailscale0`＋LAN 限定、さらに `sshd` を公開鍵認証のみ（パスワード認証・root ログイン無効）へ制限済み。外部ブルートフォース攻撃面がない状態で `fail2ban` を常駐させるとメモリ消費と LAN 内自己ロックアウトのリスクだけが増えるため不採用とした
- **`.env` や `hosts.yml` へ読取監視（`-p rwa`）を掛ける案**：5 分〜日次の既存 cron 群が毎回 `.env` を読み込むため大量の誤報が発生し、ログ肥大化とアラート疲れを招くため書込・属性変更（`-p wa`）へ限定した
- **Falco / eBPF ランタイム IDS の導入**：コンテナ syscall 全監視は高性能だが、12 GB RAM の自宅検証ホストでは常駐メモリ・カーネルヘッダ追従・ルール調整コストが過大なため、`auditd` 最小ルールを選んだ

## 実機適用と稼働確認（完了）

- 実行コマンド：`ssh -t infra-admin@100.64.0.10 'sudo /home/infra-admin/dev/home-infra/stacks/zabbix/install_audit_monitoring.sh'`
- 稼働結果：
  - `auditd`：`active` / `enabled`
  - `home-infra-audit-monitor.timer`：`active` / `enabled`（5 分周期）
  - `home-infra-audit-monitor.service`：初回実行 `status=0/SUCCESS`・`processed: 5; failed: 0`
  - Zabbix 最新値：`audit.service.active=1`・`audit.events.critical=0`・`audit.events.sudo=0`・`audit.events.total=0`・`audit.events.summary=ok (0 tracked events)`、新トリガー誤発報 `0` 件
