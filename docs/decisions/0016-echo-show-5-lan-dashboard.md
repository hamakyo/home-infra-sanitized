# <sample-date> Echo Show 5 常時表示ダッシュボードに独立 LAN 専用コンテナ＋最小化 JSON 配信を選んだ

状態： 決定（構築済み）

## 背景

Echo Show 5（第1世代・Fire OS 6575.1・`960×480`）を標準 OS のまま Silk ブラウザで常時表示し、大きな時計と自宅基盤の稼働状況（`infra.json` ベース）をひと目で確認できるようにする要件が生じた。既存の統合ポータル（`https://status.home.example.com`）は Tailscale 閉域＋Authentik Passkey/MFA で保護されており、Tailscale 未対応かつ MFA 操作が煩雑な Echo Show 5 からはそのまま利用できない。また、不要になった際に既存サービスへ影響を与えず完全に元へ戻せる構成が求められた。

## 決定

- **独立スタック構成**：既存の `stacks/caddy/`・`stacks/authentik/`・`stacks/status/` は一切変更せず、独立した `stacks/echo-dashboard/`（`caddy:2-alpine` 静的配信コンテナ `echo-dashboard`・専用ブリッジ網 `echo-dashboard-net`・非 root UID `1000:1000`・`read_only: true`・`cap_drop: ALL`）を新設する
- **LAN 限定の二層アクセス制御**：ホスト側ポートは `192.168.50.4:8088`（有線 LAN `eno1`）のみへバインドして Tailscale 網（`100.64.0.10`）から遮断し、さらにコンテナ内 Caddyfile の `remote_ip` で自宅 LAN（既定 `192.168.50.0/24`、`ECHO_ALLOWED_CIDRS` で単一 IP へ狭められる）以外の接続を `403 Forbidden` で拒否する
- **最小化サニタイズ JSON**：`build_echo_status.py` を 5 分 `cron`（`1-59/5 * * * *`）で実行し、既存 `infra.json` から許可リスト項目（稼働総合判定・Zabbix 障害件数・コンテナ稼働数・ホスト負荷/メモリ/ディスク使用率・定期ジョブ 4 本の状態）のみを `~/.local/state/echo-dashboard/data/status.json` へ投影する。URL・ホスト名・コンテナ名・CVE・脆弱ソフト版数・スナップショット ID・個人情報は一切出力しない
- **Silk 常時表示対策**：標準 Fire OS のまま Silk の自動ホーム復帰を抑止するため、同一オリジンの 10 秒無音 WAV（`silence.wav`）の `<audio loop>` 再生と Screen Wake Lock API・全画面化を初回 1 タップで有効化し、30 秒間隔の監視で再生継続を保つ
- **DR スタック順からの分離**：本ダッシュボードは任意の表示端末向けであり秘密情報（`.env`）を持たないため、`ansible/inventory/group_vars/infra_hosts.yml` の `infra_stack_order`（`.env` 必須検証あり）へは含めず、DR 復旧と独立して追加・撤去できる形にする

## 落とした案と理由

1. **既存 `stacks/caddy/` へ LAN ポートを追加し、Authentik をバイパスする専用ルートを作る案**
   - 既存 `caddy` コンテナは全 7 本の HTTPS 窓口と `CF_API_TOKEN`・`proxy`/`opencode-proxy` 網を束ねているため、設定変更や再起動の影響範囲が広く、独立ロールバック要件と相性が悪いため見送った
2. **既存の `infra.json` をそのまま Echo Show 5 へ配信する案**
   - `infra.json` には内部 URL（`*.home.example.com`）・監視ホスト名・全コンテナ名・CVE と脆弱パッケージ版数・restic スナップショット ID が含まれる。認証なしの LAN 配信へ流すと最小権限に反するため見送った
3. **Echo Show 5 の OS 書き換え・サイドロードで専用キオスクアプリや Tailscale を導入する案**
   - Fire OS 6575.1 を書き換えず標準機能のまま運用し、いつでも元に戻せる前提に反するため見送った
4. **自宅 LAN 上の自己署名 HTTPS 配信とする案**
   - Silk ブラウザでの証明書警告・恒久信頼操作が煩雑で再起動時の復帰性を損なう。配信内容から個人情報・秘密情報・内部詳細を完全除外し、二重 NAT 配下の自宅 LAN 読み取り専用に限定することで HTTP 配信の運用性を採った

## 影響

- `stacks/echo-dashboard/`（`compose.yaml`・`Caddyfile`・`build_echo_status.py`・`test_build_echo_status.py`・`.env.example`・`web/{index.html,app.css,app.js,silence.wav}`）を追加
- `ubuntu-desktop` の `crontab` へ 1 行（`1-59/5 * * * * ... build_echo_status.py`）を追加（変更前バックアップは `/home/infra-admin/.local/state/infra-backup/recovery/pre-echo-dashboard-<timestamp>.tar.gz` に保存）
- 常駐コンテナ数は 22 → 23（増加メモリ約 `10.8 MiB`、空きメモリ約 `6.9 GiB` に対し軽微）
- 既存 `portal.home.example.com`・Authentik・Caddy・Tailscale ACL への変更なし
