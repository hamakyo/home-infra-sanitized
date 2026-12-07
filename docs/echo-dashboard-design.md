# Echo Show 5 自宅基盤監視＋時計ダッシュボードの設計

状態： 運用中（`http://192.168.50.4:8088/` の独立コンテナ `echo-dashboard`・LAN `192.168.50.0/24` 限定配信・`build_echo_status.py` 5 分同期・Silk 向け無音音声ループ常時表示対策 稼働中）

Echo Show 5（第1世代・Fire OS 6575.1・`960×480`）の標準 Silk ブラウザで、自宅基盤の稼働状況と大きな時計を常時表示するための LAN 限定・読み取り専用ダッシュボード設計。採用判断と落とした案は [Echo Show 5 常時表示ダッシュボードに独立 LAN 専用コンテナ＋最小化 JSON 配信を選んだ](decisions/0016-echo-show-5-lan-dashboard.md) を参照。

## アーキテクチャと独立境界

既存の `stacks/caddy/`・`stacks/authentik/`・`stacks/status/` には一切手を加えず、`stacks/echo-dashboard/` と `~/.local/state/echo-dashboard/` へ完全に分離して配置する。

1. **配信 URL（自宅 LAN 限定）**：`http://192.168.50.4:8088/`
2. **専用コンテナ（`echo-dashboard`）**：`stacks/echo-dashboard/compose.yaml`（`caddy:2-alpine`・`user: 1000:1000`・`read_only: true`・`tmpfs /tmp`・`cap_drop: ALL`・`no-new-privileges: true`・`mem_limit: 96m`・`pids_limit: 32`・実測メモリ約 `10.8 MiB`）
   - 独立ブリッジ網 `echo-dashboard-net` のみに所属し、`proxy`・`opencode-proxy`・`infra-dwh-net`・`rag-mcp-net` とは接続しない
   - 静的アセット（`./web:/srv/echo-web:ro`）と状態データ（`~/.local/state/echo-dashboard/data:/srv/echo-data:ro`）を別マウントポイントへ読み取り専用でマウント
3. **ネットワーク・アクセス制限（二層防御）**：
   - **バインド分離**：ホスト側は `192.168.50.4:8088`（`eno1`）のみを待ち受け、`100.64.0.10`（Tailscale）と `0.0.0.0` には一切バインドしない（Tailscale 側からの接続拒否を実測確認済み）
   - **送信元 IP 制限**：`stacks/echo-dashboard/Caddyfile` の `remote_ip` で既定 `192.168.50.0/24`（自宅 LAN のみ）を許可し、範囲外の送信元へは `HTTP 403 Forbidden` を返す（非 LAN IP `172.29.0.x` からの `403` を実測確認済み）
   - **単一 IP 絞り込み（任意）**：既設ホームルーター で Echo Show 5 へアドレス予約を割り当てた後は、`stacks/echo-dashboard/.env` に `ECHO_ALLOWED_CIDRS=<Echo Show 5 IP>/32`（管理端末からも見る場合は空白区切りで併記）を設定して再起動するだけで単一端末限定へ絞り込める
4. **レスポンスヘッダー**：厳格 CSP（`default-src 'self'; img-src 'self'; media-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`）・`X-Frame-Options: DENY`・`X-Content-Type-Options: nosniff`・`Referrer-Policy: no-referrer`・`-Server`・`/data/*` は `Cache-Control: no-store`

## データ最小化（サニタイズ境界）

`stacks/echo-dashboard/build_echo_status.py` を `cron`（`1-59/5 * * * *`：`build_infra_status.py` 実行の 1 分後）で非定常駐実行し、既存の `~/.local/state/portal/site/infra.json` を読み取り専用で参照して、許可リスト方式で `~/.local/state/echo-dashboard/data/status.json` をアトミック生成する。

| 項目 | 出力する情報（許可リスト） | 除外する情報 |
| --- | --- | --- |
| 全体状態 | `overall_status`・安全化済み要約アラート最大 3 件・`generated_at`・元データ鮮度 | 内部 URL（`*.home.example.com`）・生エラー文 |
| ホスト | 稼働日数・1 分 Load・メモリ使用率 `%`・ディスク 2 領域のラベルと使用率 `%` | ホスト名・実マウントパス（`/mnt/files` 等）・容量詳細 |
| コンテナ | 総数・稼働数・healthy 数・unhealthy 数・異常件数 | 個別コンテナ名・イメージ・構成一覧 |
| Zabbix | 監視状態・監視ホスト数・未解決障害件数・障害の深刻度ラベルと開始時刻（最大 2 件） | 監視対象ホスト名（`workstation-01` 等）・IP・トリガー詳細 |
| 定期ジョブ | 4 ジョブの表示名・状態・最終実行時刻（`HH:MM`）・経過時間 | restic スナップショット ID・dbt 件数・詳細ログ |
| DWH / CVE | なし（全面除外） | CVE 一覧・脆弱パッケージ版数・MFA/資産詳細 |

## UI と Silk ブラウザ常時表示対策

- **レイアウト**：SAP Fiori Horizon（Morning / Evening 切替付き）基調の 2 カラム非対称構成。`960×480` および `640×320`（`dpr=1.5` 相当）の両方でスクロールゼロを Headless Chrome で確認済み
- **自動更新と耐障害性**：60 秒ごとに `data/status.json` を `cache: 'no-store'`（8 秒タイムアウト）で取得する。一時的な通信断や遅延時は前回取得済みの表示を崩さず保持したまま再試行状態を示し、復帰後に自動回復する。元データが 20 分以上更新されていない場合は鮮度警告を表示する
- **常時表示対策（`keep-silk-open` 相当）**：Silk ブラウザは無操作 10〜15 分でホーム画面へ戻るため、同一オリジンの 10 秒無音 WAV（`silence.wav`）を `<audio loop>` でループ再生する仕組みを組み込んでいる。初回に画面右上の「常時表示 OFF」（または左下の案内バー）を 1 回タップすると再生を開始し、対応環境では Screen Wake Lock API と全画面化も併用する。30 秒間隔の監視と `visibilitychange` で意図しない停止からの自動復帰を行う

## Echo Show 5 での表示手順

1. Echo Show 5 が自宅 Wi-Fi（既設ホームルーター `192.168.50.0/24`）に接続されていることを確認する
2. Echo Show 5 に「アレクサ、シルクを開いて」と話しかけて Silk ブラウザを起動する
3. アドレスバーへ `http://192.168.50.4:8088/` を入力して開く（次回以降はブックマークから 1 タップで開ける）
4. 画面右上の **「常時表示 OFF」** ボタン（または左下案内バー）を 1 回タップし、表示が **「常時表示 ON」** に変わったことを確認する
5. 必要に応じて右上の「夜間 / 昼間」で配色を切り替える。アドレスバーが残る場合は Silk の画面上部メニューからアドレスバー非表示（または右上の「全画面」）を使う

## 変更前バックアップとロールバック手順

構築前に `ubuntu-desktop` の既存設定一式（`crontab -l`・`stacks/caddy/{Caddyfile,compose.yaml}`・`stacks/status/{compose.yaml,build_infra_status.py}`・`ansible/inventory/group_vars/infra_hosts.yml`・`git HEAD`・`docker ps -a`・`ss -tlnp`）を退避済み。

- **バックアップ保管先**：`ubuntu-desktop` 上の `/home/infra-admin/.local/state/infra-backup/recovery/pre-echo-dashboard-<timestamp>.tar.gz`（権限 `600`）
- **SHA-256 検証ファイル**：`/home/infra-admin/.local/state/infra-backup/recovery/pre-echo-dashboard-<timestamp>.tar.gz.sha256`（`<sha256-digest>`）

### 完全ロールバック手順（`ubuntu-desktop` 上で実行）

既存 Caddy・Authentik・統合ポータルは未変更のため、以下の 3 手順で変更前の状態へ完全に復元できる。

```bash
# 1. 専用コンテナと専用ネットワークを停止・削除
docker compose -f /home/infra-admin/dev/home-infra/stacks/echo-dashboard/compose.yaml down --remove-orphans

# 2. 変更前バックアップから crontab を復元
tar -xzf /home/infra-admin/.local/state/infra-backup/recovery/pre-echo-dashboard-<timestamp>.tar.gz \
  -O pre-echo-dashboard-20261206-164011/crontab.bak | crontab -

# 3. 専用データ領域を削除
rm -rf /home/infra-admin/.local/state/echo-dashboard
```
