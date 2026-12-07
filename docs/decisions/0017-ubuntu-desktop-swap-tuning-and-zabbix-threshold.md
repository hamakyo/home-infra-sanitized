# <sample-date> ubuntu-desktop の vm.swappiness 調整と Zabbix スワップ警告しきい値見直し

状態： 決定（Zabbix マクロ適用済み・OS 実機反映は sudo 実行待ち）

## 背景

<sample-date> 03:35〜04:27 JST にかけて、`ubuntu-desktop` で Zabbix の `Linux: High swap space usage (less than 50% free)`（Severity: Warning・Discord 通知対象）が発生・復旧を繰り返した（Problem ID `168`・`170`、Free `49.94%` / `49.99%`）。

実機確認の結果、実メモリ不足ではなく次の要因による境界線上のフラッピングだった。

- 実メモリ：合計 `11,843 MiB`（約 11.6 GiB）に対し使用中 `4,526 MiB`・`buff/cache` `6,417 MiB`・実質空き（`available`）`7,317 MiB` と十分な余裕あり
- スワップ：`2,048 MiB / 4,095 MiB`（空き `49.99%`）、`vmstat` 上の `si`/`so` はほぼ `0` で性能劣化なし
- 原因：連続稼働 9 日 17 時間のあいだ Ubuntu 既定の `vm.swappiness = 60` で動作しており、カーネルがファイルキャッシュを優先して `mysqld` や NetBox / Authentik 系の待機メモリを少しずつスワップへ退避した結果、01:30〜02:00 の日次バックアップ・Repolica の I/O を契機に 50% をわずかに下回った

## 決定

1. **Zabbix ホスト単位マクロでスワップ警告しきい値を 20% 未満へ調整（適用済み）**
   - `ubuntu-desktop`（`hostid: 10821`）にホストマクロ `{$SWAP.PFREE.MIN.WARN} = 20`（`hostmacroid: 9382`）を設定し、テンプレート `Linux by Zabbix agent`（`10001`）既定の `50` をホスト単位で上書きした
   - トリガー `33219`（`Linux: High swap space usage`）の展開条件が `max(/ubuntu-desktop/system.swap.size[,pfree],5m)<20 and last(/ubuntu-desktop/system.swap.size[,total])>0` となったことを確認済み
2. **`ubuntu-desktop` の `vm.swappiness` を `10` に下げて永続化し、既存スワップを解放（IaC 整備済み・実機 `sudo` 適用待ち）**
   - Ansible `base_hardening` ロールへ `/etc/sysctl.d/99-vm-swappiness.conf`（`vm.swappiness = 10`、`group_vars` `infra_vm_swappiness: 10`）を追加し、`stacks/backup/backup_phase1_db.py` の `HOST_ETC_FILES` にも登録した
   - 実機への `/etc/sysctl.d/99-vm-swappiness.conf` 配置・`sysctl --system`・`swapoff -a && swapon -a` は `sudo` パスワードが必要なため、管理者端末から実行する

## 落とした案と理由

1. **様子見（設定変更なし）案**
   - 実メモリに余裕があり稼働影響はないが、スワップ 50% 境界で Discord 警告通知が断続的に鳴り続け、本来の異常通知が埋もれるため見送った
2. **Zabbix トリガー無効化またはテンプレート本体（`10001`）の直接編集案**
   - トリガーを無効化すると真のメモリ逼迫によるスワップ急増を検知できなくなる。またテンプレート本体を書き換えると他ホストや今後のテンプレート更新へ影響するため、標準のホスト単位マクロ上書き（`{$SWAP.PFREE.MIN.WARN}`）を選んだ
3. **スワップ自体を恒久無効化する案**
   - 日次バックアップやコンテナ再起動時の一時的なメモリスパイクで OOM Killer が即発火するリスクを避けるため、4 GB のスワップファイルは維持したまま `vm.swappiness = 10` で待機ページの過剰なスワップアウトだけを抑える構成にした

## 影響と戻し方

- **影響**：実メモリに余裕がある平時のスワップ蓄積と 50% 境界での誤報フラッピングが解消される一方、空きスワップ 20% 未満（使用量 3.2 GB 超）の異常時は引き続き Discord へ警告が飛ぶ
- **戻し方**：
  - Zabbix：`ubuntu-desktop` のホストマクロ `{$SWAP.PFREE.MIN.WARN}` を削除すればテンプレート既定の `50` へ戻る
  - OS：`/etc/sysctl.d/99-vm-swappiness.conf` を削除して `sudo sysctl -w vm.swappiness=60` を実行すれば既定へ戻る
