# ファイルサーバー share の 1 日おきクリーンアップにローカル restic 退避→削除方式（案 A）を選んだ

状態： 構築済み（実機稼働・復元検証済み）

## 背景

`/mnt/files/share` は admin-laptop・`workstation-01`・mobile-ios 間のファイル受け渡し領域として利用しているが、放置すると一時ファイルが溜まり続ける。1 日おきに自動クリーンアップしつつ、いざというときに過去のファイルを取り出せる仕組みを、Backblaze B2 の従量課金を増やさずに実現する必要があった。

## 決定内容

1. **ローカル `restic` リポジトリへの 2 段階退避→削除（`stacks/backup/cleanup_share.py`）**
   - 退避先：`ubuntu-desktop` ローカルの `/home/infra-admin/.local/share/home-infra/share-archive-restic`（`chmod 0700`・`/` 空き容量 `115 GiB` 上に配置し、`/mnt/files` の残り `15 GiB` を圧迫しない）
   - 暗号化・認証：`stacks/backup/.env` の既存 `RESTIC_PASSWORD` と `RESTIC_BIN` を流用し、`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` は環境変数から明示的に除去して B2 へ誤送信されない構造とした（`.env` へ新規キー追加なし）
   - 実行周期：1 日おき `02:15 JST`（`15 2 */2 * *`・既存 `01:30` DB バックアップ / `01:45` `important` バックアップ / `02:00` Repolica と非重複）、毎月 1 日 `02:50 JST` に `--check`（`--read-data-subset=10%`）を実行
   - 削除対象と保持：最終更新から **48 時間以上経過したファイル** のみを削除対象とし（作業中ファイルの即時消失を防止）、スナップショットは **直近 30 日分（`--keep-within 30d`）** を自動保持・剪定する
2. **データ消失を防ぐ安全ガード**
   - `/mnt/files` が未マウントの場合は即エラー停止（`os.path.ismount`）
   - `restic backup` が終了コード 0 かつ有効な `snapshot_id` を返した後にのみ削除フェーズへ進む
   - 各ファイルの削除直前に `(st_size, st_mtime_ns)` を再照合し、退避中に更新されたファイルは削除をスキップする（TOCTOU 防御）
   - ローカルリポジトリの容量上限ガード（既定 `10 GiB`）を設け、`/` 領域の枯渇を防ぐ
   - 実行ログ（`~/.local/state/infra-backup/runs-share-cleanup/*.json`・`0600`）には件数・容量・`snapshot_id` のみ記録し、個別ファイル名は書き出さない
3. **復元インターフェースの統一**
   - `stacks/backup/run_restic.py` に `--share-archive` オプションを追加し、既存の `--fileserver` と同じ操作感で `snapshots` / `ls` / `restore` を実行できるようにした

## 落とした案と理由

1. **案 B：隠しアーカイブフォルダ（例：`/mnt/files/.share-archive/YYYY-MM-DD/`）へ移動して N 日後に削除する案**
   - Finder / エクスプローラーから直接開ける利点はあるが、非圧縮・重複排除なしのため大きな一時ファイルを繰り返し置くと `/mnt/files`（上限 `49 GiB`・現況空き `15 GiB`）を圧迫しやすい。既存 `restic` の重複排除・圧縮・世代管理を活かす案 A を採用した。
2. **案 C：Backblaze B2 の別パスへ退避してから削除する案**
   - `share` は一時受け渡し用途であり、大きな動画や仮ファイルを置いた際に B2 のストレージ課金・API コストが膨らむ。`docs/fileserver.md` の「`share` は B2 対象外」の方針を維持するため不採用。

## 検証結果（実測）

- 単体テスト `stacks/backup/test_cleanup_share.py`：ローカル・`ubuntu-desktop` ともに 5/5 合格（AWS 資格情報除去・プレースホルダ拒否・48 時間経過判定と空ディレクトリ整理・TOCTOU 更新ファイル保護・未マウント拒否）
- `ubuntu-desktop` 隔離 E2E テスト（実機 `restic` 使用）：`--init` → `--dry-run` → `backup`（`snapshot=<sample-id>`）→ 50 時間前ファイル削除＆新規ファイル保持＆空ディレクトリ削除 → `restic restore` の SHA-256 完全一致（`<sample-sha256>`）を確認
- 実機本番リポジトリ初期化・`--dry-run`・初回ベースライン `--backup-only`・`--check`・crontab 登録を実施

## 関連ファイル

- スクリプト・テスト：[`stacks/backup/cleanup_share.py`](../../stacks/backup/cleanup_share.py)・[`stacks/backup/test_cleanup_share.py`](../../stacks/backup/test_cleanup_share.py)・[`stacks/backup/run_restic.py`](../../stacks/backup/run_restic.py)
- Ansible crontab テンプレート：[`ansible/roles/backup_and_cron/templates/user.crontab.j2`](../../ansible/roles/backup_and_cron/templates/user.crontab.j2)
- 構成ドキュメント：[`docs/fileserver.md`](../fileserver.md)
