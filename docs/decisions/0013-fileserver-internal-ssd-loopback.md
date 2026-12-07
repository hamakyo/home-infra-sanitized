# <sample-date> 暫定ファイルサーバーを外付け USB SSD から内蔵 SSD の 50 GB ループバック ext4 へ切り替えた

状態： 決定（適用・実測確認済み）

## 決めたこと

- `ubuntu-desktop` の暫定ファイルサーバー（`/mnt/files`）の保存先を、外付け USB SSD（`EXAMPLE 外付け USB SSD 480 GB`・USB ID `XXXX:YYYY`）から **内蔵 SATA SSD（`/dev/sda2`）上の固定上限 50 GB ループバック `ext4` イメージ（`/var/lib/home-files/files.img` → `/mnt/files`）** へ切り替える
- 外付け USB SSD は `ubuntu-desktop` から物理抜去し、不要になった USB 安定化設定（`/etc/modprobe.d/usb-ssd-disable-uas.conf`・`/etc/udev/rules.d/99-usb-ssd-no-autosuspend.rules`）および Ansible の `fileserver_usb` 固有設定を削除して `fileserver` ロールへ整理する
- あわせて Zabbix の `Zabbix server` ホストに重複適用されていた `Linux by Zabbix agent` テンプレートを解除し（`Zabbix server health` のみ残す）、OS アラートを `ubuntu-desktop` ホストへ一本化する

## 背景

- `EXAMPLE 外付け USB SSD 480 GB`（`XXXX:YYYY`）は <sample-date> の検証時点で、UAS 無効化・autosuspend 無効化・`max_sectors_kb=128` 適用後も連続書き込み `0.78 GiB`（USB 3.0）／`1.56 GiB`（USB 2.0）で `xhci_hcd` の USB デバイスリセットが再現していた
- さらに <sample-date> `06:59 JST`、アイドル状態でも `zabbix-agent2` の 1 分周期 `smartctl -a /dev/sdb -d sat -j` に対して `/dev/sdb` が I/O 無応答となり、`[usb-storage]`・`udisksd`・`dumpe2fs`・`smartctl` の計 19 プロセスが D 状態（割り込み不可スリープ）で滞留、Load Average が `17.65` まで上昇して Zabbix から二重アラートが発報する事象が発生した（抜去により即座に D 状態 `0 件`・Load Average `0.61` まで回復）
- 一方で内蔵 SATA SSD（`/dev/sda2`・全体 `218 GiB`）には空き `156 GiB`（使用率 25%）の余裕があり、本番 NAS（`UGREEN NASync DXP4800 Plus`）導入までのつなぎ用途であれば内蔵 SSD へ切り替える方が障害面・運用面の両方で合理的と判断した

## 落とした案と理由

- **外付け USB SSD の SMART 監視だけ除外して継続運用する案**：
  - アイドル時の SMART ポーリング起因ハングは避けられても、過去実測どおり GB 級の連続書き込みで USB リセットが再発する構造的弱点が残るため見送った
- **内蔵 SSD の通常ディレクトリ（`/srv/files` 等）をそのまま Samba 共有する案**：
  - 容量上限がないため誤って大量コピーした際に `/`（OS・Docker・全 21 コンテナの DB）を埋め尽くして基盤全体を停止させるリスクがあり、`backup_fileserver.py` のマウントポイント検証ガード（`os.path.ismount("/mnt/files")`）も活かせないため見送った
- **内蔵 SSD のパーティションをオンライン縮小して別パーティションを切る案**：
  - 稼働中のルート `ext4`（`/dev/sda2`）をライブ縮小できずメンテナンス停止とデータ破損リスクが大きいうえ、本番 NAS 導入後の撤去・再統合にも手間がかかるため見送った
- **セルフパワー USB ハブを追加購入して USB SSD を延命する案**：
  - 本番 NAS 購入までの暫定用途に対して一時的な追加投資をするより、既存の内蔵 SATA SSD（空き `156 GiB`）を使う方が低コストかつ高信頼なため見送った

## 運用上の注意

- `mkfs.ext4` のデフォルト discard（TRIM）により `/var/lib/home-files/files.img` は **最大上限 `50 GB`（実効 `49 GiB`）のシンプロビジョニング相当** として動作する（空状態での `/` 空きは `155 GiB` 維持。最大でも `50 GB` を超えて `/` を圧迫しないが、`/` 側の総消費量自体は Zabbix で引き続き監視する）
- 単体 SSD のため冗長性がない前提は変わらない。失えない書類等は `/mnt/files/important` へ置き、毎朝 `01:45 JST` の Backblaze B2 暗号化バックアップ（`backup_fileserver.py`）で保護する
- 本番 NAS（Phase 3）へ移行した後は、`/mnt/files` をアンマウントして `/etc/fstab` 行と `/var/lib/home-files/files.img` を削除するだけでクリーンに撤去できる
