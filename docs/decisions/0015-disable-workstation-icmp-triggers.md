# <sample-date> workstation-01 の Zabbix ICMP Ping トリガーをホスト単位で無効化した

状態： 決定（適用済み）

## 背景

`workstation-01`（Windows PC・グループ `Home/PC`・Tailscale IP `100.64.0.40`）は常時稼働サーバーではなく、スリープや電源断が日常的に発生する。Zabbix 8.0 LTS でテンプレート `ICMP Ping` を適用していた結果、直近 14 日間（〜 <sample-date>）だけで `ICMP Ping: Unavailable by ICMP ping`（深刻度：重度の障害）が 30 件、`ICMP Ping: High ICMP ping response time` が 2 件発火した（比較として `laptop-01` は同期間 4 件）。

Discord 通知アクション（`Report problems to Zabbix administrators`）は当初から `Home/PC` グループを除外しているためチャット誤報は出ていなかったが、Zabbix 上に未解決障害として立つことで次の 4 か所に継続的なノイズが出ていた。

- Zabbix Web UI の障害一覧
- 統合ポータル（`https://status.home.example.com`）の基盤ヘルス帯と「基盤」タブの未解決障害バッジ
- Grafana BI（`mart_infra_kpi_daily.active_zabbix_problems`）
- 隔離 OpenCode の日次ヘルスレポート

## 決定

- **ホスト単位トリガー無効化**：`workstation-01` ホスト上の ICMP Ping トリガー 3 本を Zabbix API（`trigger.update`・`status=1`）で無効化した（既存オープン障害 `eventid 158` も Zabbix API 経由でクローズ済み）
  - `33202`：`ICMP Ping: Unavailable by ICMP ping`
  - `33203`：`ICMP Ping: High ICMP ping loss`
  - `33204`：`ICMP Ping: High ICMP ping response time`
- **アイテム収集とホスト登録の維持**：`ICMP Ping` テンプレートのリンクと 3 アイテム（`icmpping`・`icmppingloss`・`icmppingsec`）は有効のまま残し、稼働・オフライン履歴を Zabbix 上で引き続き参照できるようにする
- **他ホストへの非影響**：テンプレート本体（`23176` 等）および `laptop-01`・`home-router` のトリガーは変更せず有効のまま維持する

## 落とした案と理由

1. **`workstation-01` ホスト自体を Zabbix で無効化（監視停止）する案**
   - Ping ポーリング自体を止められるが、統合ポータルの監視ホスト一覧（`status=0` フィルタ）から `workstation-01` が外れ、稼働・オフライン履歴も取れなくなる
   - トリガーのみ無効化すれば履歴と表示を保ったまま障害ノイズだけを止められるため見送った
2. **`workstation-01` を Zabbix から削除しクライアント PC の監視を Fleet へ一本化する案**
   - `infra_dwh` の 3-Way 資産突合（`stacks/data-platform/dbt/models/marts/mart_asset_reconciliation.sql`）は `NetBox` ロールが `Workstation` または `Server` の機器に Zabbix 登録を要求しており、単純削除すると `unmonitored_in_zabbix` 扱いになる
   - `mart_asset_reconciliation.sql` の仕様変更と `laptop-01` 側の扱い統一まで範囲が広がるため、影響が最小で即座に可逆なホスト単位トリガー無効化を選んだ

## 影響

- `workstation-01` のスリープ・電源断による Zabbix 未解決障害・ポータル警告・Grafana BI 障害件数・OpenCode 日次レポートのノイズが解消される
- `workstation-01` は有効ホストのまま残るため、3-Way 資産突合（`mart_asset_reconciliation`）は引き続き `reconciled` を維持する
- 再開したくなった場合は、Zabbix UI または JSON-RPC API（`trigger.update` で `status=0`）から対象 3 トリガーを有効化するだけで元に戻せる
