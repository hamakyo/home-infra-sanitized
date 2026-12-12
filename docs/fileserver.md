# 暫定ファイルサーバーの構成（ubuntu-desktop 内蔵 SSD 50 GB ループバック）

状態： 運用中（内蔵 SSD ループバック構成へ切替・実測検証済み）

本番 NAS（`UGREEN NASync DXP4800 Plus`・未購入）を導入するまでのつなぎとして、`ubuntu-desktop` の内蔵 SATA SSD 上に固定上限 `50 GB` のループバック `ext4` 領域を切って構築した暫定ファイルサーバーの構成と運用ルール。外付け USB SSD から切り替えた意思決定の経緯は [決定記録](decisions/0013-fileserver-internal-ssd-loopback.md) を参照。

## 位置づけと利用範囲

- **役割**：macOS ノート PC・`workstation-01`・iOS 端末 間でのファイル受け渡し、軽量な作業データ置き場、本番 NAS 導入前の SMB / Tailscale 運用の先行検証
- **対象外**：単体 SSD（実効 `49 GiB`・冗長性なし）のため、Time Machine の世代保管、大量の動画・生成画像アーカイブ、バックアップなしの単一正本保管には使わない

## ストレージ・マウント構成（実測確認済み）

| 項目 | 確認値・設定 |
|---|---|
| 物理ドライブ | `ubuntu-desktop` 内蔵 SATA SSD 240 GB（`内蔵 SATA SSD 240 GB`・`/dev/sda2` 全体 `218 GiB` / 切替後空き `155 GiB`・使用率 `26%`） |
| イメージファイル | `/var/lib/home-files/files.img`（親ディレクトリ `root:root 0700`・本体 `root:root 0600`、`fallocate -l 50G` ＋ `mkfs.ext4 -m 1 -L home-files` 作成。`mkfs.ext4` のデフォルト discard により上限 `50 GB` のシンプロビジョニング相当で動作） |
| ファイルシステム | ループバック `ext4`（`/dev/loop*`・ラベル `home-files`・予約領域 `-m 1`・実効 `49 GiB` / 空き `49 GiB`） |
| マウント設定 | `/etc/fstab` に `/var/lib/home-files/files.img /mnt/files ext4 loop,defaults,noatime,nofail 0 2` を登録 |
| OS 領域保護・未マウント対策 | ループバック `ext4` の容量上限によりファイルサーバー側が満杯になっても `50 GB` で停止し、`/`（OS・Docker・全 21 コンテナ）を枯渇させない。さらに `nofail` と未マウント時 `/mnt/files` の `root:root 0555` 化により、万一の未マウント時でも自動再起動（毎日 `03:00 JST`）を阻害せず OS 側への誤書き込みを防止する |
| 書き込み性能（実測） | `dd if=/dev/zero of=/mnt/files/share/.probe_64m bs=1M count=64 conv=fdatasync` で `198 MB/s`・エラー `0` を実測確認 |

### ディレクトリ分離

- `/mnt/files/share`：通常共有・端末間の一時受け渡し用（B2 課金肥大を防ぐため B2 対象外。1 日おきにローカル `restic` アーカイブへ退避後、最終更新から 48 時間以上経過したファイルを自動クリーンアップ）
- `/mnt/files/important`：重要書類などの保管用（`restic` → Backblaze B2 `backup-home-infra-example/fileserver-important` へ毎朝 `01:45 JST` 日次暗号化バックアップ稼働中・リストア訓練済み）
- `/mnt/files/lost+found`：`ext4` 標準のシステム修復用ディレクトリ（`root` 専用のため `veto files = /lost+found/` で SMB クライアントから非表示）

## 共有サービス（Samba / SMB3）とセキュリティ設計

構成ファイル・導入スクリプトは [stacks/fileserver/](../stacks/fileserver/) で管理する。

| 項目 | 設定 |
|---|---|
| ソフトウェア | `smbd 4.19.5-Ubuntu`（ホストネイティブ稼働・`nmbd` 無効・TCP `445` のみ） |
| プロトコル・暗号化 | `server min protocol = SMB3`・`smb encrypt = required`（暗号化強制・Issue #9）・`server multi channel support = no`（到達不能な Docker ブリッジ `172.x.0.1` の誤広告による macOS Finder 遅延を防止） |
| 認証 | `map to guest = never`（ゲスト完全禁止）・`valid users = infra-admin`（Ubuntu ログインとは別の Samba 専用パスワードを設定。保管場所：手元控え、将来 1Password へ集約） |
| ネットワーク隔離 | `tailscale0` が `/32` の `POINTOPOINT` TUN インターフェースであり Samba の `bind interfaces only = yes` でスキップされる仕様のため、`bind interfaces only = no` とし、**ホスト UFW**（`eno1` の `192.168.50.0/24` と `tailscale0` のみ `445/tcp` 許可）＋ **Samba `hosts allow`**（`127.0.0.1`・`::1`・`192.168.50.0/24`・`100.64.0.0/10`・`fd7a:115c:a1e0::/48`、`hosts deny = ALL`）の二重防御を適用。Docker コンテナ（`caddy` から `172.18.0.1:445`）からの到達遮断を実測確認済み |
| macOS / iOS 対応 | `vfs objects = fruit streams_xattr`（`fruit:metadata = stream`）＋ Avahi `_smb._tcp` 広告（`/etc/avahi/services/samba.service`） |
| 起動順序 | `/etc/systemd/system/smbd.service.d/10-after-tailscaled.conf` で `network-online.target`・`tailscaled.service`・`mnt-files.mount` の後に起動 |

## 各端末からの接続方法

共有名はいずれも `files`、ユーザー名は `infra-admin`（設定した Samba 専用パスワードを使用）。

| 端末 | 自宅 LAN（高速・優先） | Tailscale（自宅外含む） |
|---|---|---|
| macOS ノート PC（Finder → `Cmd+K`） | `smb://192.168.50.4/files`（または `smb://ubuntu-desktop.local/files`） | `smb://100.64.0.10/files` |
| Windows `workstation-01`（エクスプローラー） | `\\192.168.50.4\files` | `\\100.64.0.10\files` |
| iOS 端末（「ファイル」→ サーバへ接続） | `smb://192.168.50.4`（認証後に `files` を選択） | `smb://100.64.0.10`（認証後に `files` を選択） |

## 監視・バックアップと運用

- **Backblaze B2 日次バックアップ（稼働中・<sample-date> ループバック移行後 `--dry-run` 確認済み）**：`/mnt/files/important` のみを対象に [stacks/backup/backup_fileserver.py](../stacks/backup/backup_fileserver.py) が毎朝 `01:45 JST` に `restic` 暗号化退避（`backup-home-infra-example/fileserver-important`、保持 `日次7 / 週次4 / 月次12 --prune`、毎月 1 日 `02:45 JST` に `--check` 実行）。`/mnt/files` が未マウントの場合は空ディレクトリでの誤上書きを防いで即座に失敗扱いとし、Zabbix Trapper（`backup.fileserver.*` 5 項目・失敗 / 28 時間未成功の 2 トリガー）から Discord へ通知する。リストア訓練結果と詳細手順は [docs/backup-design.md](backup-design.md) を参照
  ```bash
  python3 ~/dev/home-infra/stacks/backup/run_restic.py --fileserver snapshots --compact
  python3 ~/dev/home-infra/stacks/backup/run_restic.py --fileserver restore latest --target /tmp/restore-fileserver
  ```
- **`/mnt/files/share` の 1 日おきローカル `restic` 退避＆自動クリーンアップ（稼働中）**：[stacks/backup/cleanup_share.py](../stacks/backup/cleanup_share.py) が 1 日おき（`15 2 */2 * *`・`02:15 JST` サンプル設定）に `/mnt/files/share` をローカル `restic` リポジトリ（`/home/infra-admin/.local/share/home-infra/share-archive-restic`・`0700`・既存 `RESTIC_PASSWORD` を流用し AWS/B2 資格情報は除去）へスナップショット退避し、終了コード 0 と有効な `snapshot_id` を確認した後のみ **最終更新から 48 時間以上経過したファイル** を削除・空ディレクトリを整理する（削除前の TOCTOU 再照合・未マウント時停止・上限容量ガード `10 GiB`・直近 `30d` 保持の自動 `forget --prune`・毎月 1 日 `02:50 JST` に `--check` 実行）。選定経緯は [決定記録](decisions/0027-fileserver-share-local-restic-cleanup.md) を参照。復元手順：
  ```bash
  python3 ~/dev/home-infra/stacks/backup/run_restic.py --share-archive snapshots --compact
  python3 ~/dev/home-infra/stacks/backup/run_restic.py --share-archive restore latest --target /tmp/restore-share
  ```
- **Zabbix 監視**：`ubuntu-desktop` のネイティブ `zabbix-agent2` が `/` と `/mnt/files` の容量・inode（`vfs.fs.get[short]` LLD）および内蔵 SSD（`/dev/sda`）の SMART を監視し、`backup.fileserver.*` 5 項目で B2 退避の成否と鮮度を監視する
- **再現・再適用手順**：
  ```bash
  sudo bash ~/dev/home-infra/stacks/fileserver/setup_host.sh
  ```
  冪等設計のため、既に `/var/lib/home-files/files.img` が `ext4`（ラベル `home-files`）かつユーザー登録済みの状態ではフォーマットとパスワード設定をスキップし、設定ファイル・UFW のみ再適用する（容量指定は `--size-gb <N>`、パスワード変更時は `--reset-password` を付与）
- **旧外付け USB SSD からの移行履歴（〜 <sample-date>）**：
  - 初期構築時は `EXAMPLE 外付け USB SSD 480 GB`（480 GB・USB ID `XXXX:YYYY`）を直結していたが、UAS 無効化・autosuspend 無効化・`max_sectors_kb=128` 適用後も連続書き込み（USB 3.0 `0.78 GiB`／USB 2.0 `1.56 GiB`）で `xhci_hcd` USB リセットが再現し、さらに <sample-date> `06:59 JST` に Zabbix の 1 分周期 `smartctl /dev/sdb` で I/O 無応答（19 プロセス D 状態・Load Average `17.65`）が発生したため物理抜去し、現行の内蔵 SSD ループバック構成へ切り替えた
  - 切替にあわせて旧 `/etc/modprobe.d/usb-ssd-disable-uas.conf` と `/etc/udev/rules.d/99-usb-ssd-no-autosuspend.rules` は削除済み
- **本番 NAS 移行後の撤去手順**：`sudo systemctl stop smbd && sudo umount /mnt/files` のうえ `/etc/fstab` の該当行と `/var/lib/home-files/files.img` を削除する
- **将来の拡張余地**：ブラウザ操作が必要になれば軽量な `FileBrowser`（`https://files.home.example.com`＋Authentik Forward Auth）を追加可能
