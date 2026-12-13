# ADR-0033 手元の ELEGOO UNO R3 と DHT11 を ubuntu-desktop へ USB 直結し Zabbix Trapper 室内温湿度監視を導入した

状態： 決定済み（第 1 段階＋第 2 段階 `LCD1602`・RGB LED・夜間消灯・ページ切替ボタン・Grafana 構築・稼働確認済み）

## 背景

手元にあった ELEGOO Arduino 用 UNO R3 スターターキットを自宅基盤の運用へ活かすにあたり、追加購入なしで既存監視基盤（Zabbix 8.0 LTS・Discord・n8n `WF01`・将来の `4POSTRACK25U` ラック内温度監視）へ無理なく接続できる構成を選定する必要があった。

## 決定したこと

- **第 1 段階（稼働中）**：`ELEGOO UNO R3` と 3 ピン `DHT11` 温湿度センサー（`S`→`D2`・`VCC`→`5V`・`-`→`GND`）を付属の USB Type-A ↔ USB Type-B ケーブル 1 本で `ubuntu-desktop` へ直結し、給電（USB バスパワー 5V）とシリアル通信（9600 bps）を同時にまかなう。
- **第 2 段階前半（稼働確認済み）**：手元キット付属の `LCD1602`（16×2）を 4-bit モード（`RS=D7`・`E=D8`・`D4=D9`・`D5=D10`・`D6=D11`・`D7=D12`・`RW/VSS/K=GND`・`A=220Ω→5V`・`V0=GND` または固定抵抗経由）で追加し、シリアル JSON 出力を維持したまま 2.5 秒おきに 1 行目 `Temp: XX.X°C`・2 行目 `Hum : XX.X%  OK|WARN|HOT!|HUM!` を 16 桁固定幅上書きで常時表示する。
- **ファームウェアと収集構成（[stacks/env-sensor/](../../stacks/env-sensor/)）**：
  - `env_sensor.ino` が 2.5 秒おきに `{"ok":true,"temp_c":...,"humidity_pct":...}` の 1 行 JSON をシリアル出力する。ビルド・書込は `ubuntu-desktop` のユーザー空間 `~/.local/bin/arduino-cli`（`arduino:avr`・`DHT sensor library`・`LiquidCrystal`）で行う。
  - 5 分 cron（サンプル設定：`*/5 * * * *`）で `env_to_zabbix.py` が `/dev/serial/by-id/usb-Arduino*` を自動解決して 2 サンプルの中央値を取り、既存 `zabbix-server` コンテナの `zabbix_sender` 経由で Zabbix Trapper 4 アイテム（`env.room.temperature_c`・`env.room.humidity_pct`・`env.sensor.status`・`env.sensor.message`）へ送信する。
  - `configure_env_monitoring.py` で高温（`>= 32°C` 15 分継続＝Warning、`>= 36°C` 10 分継続＝Average）・高湿度（`>= 80%` 30 分継続＝Warning）・読取異常または 30 分無応答（Warning）の 4 トリガーを冪等登録し、既存の Discord / n8n `WF01` 通知経路へ合流させる。
  - 最新値は `~/.local/state/env-sensor/latest.json` へ原子的保存し、将来の `echo-dashboard` 連携等の受け口とする。
- **第 2 段階後半（RGB LED＋夜間消灯＋ページ切替ボタン稼働確認済み）**：空きピン 4 本（`~D3`/`~D5`/`~D6`＝RGB LED 各 `220Ω`・`D4`＝タクトスイッチ `INPUT_PULLUP`）を追加し、既存の 5 分 cron（`env_to_zabbix.py`）が DHT11 読取・Zabbix/DWH 送信と同一セッション内で `SYNC|<level>|<p1_l1>|<p1_l2>|<p2_l1>|<p2_l2>|<night>` を 16 バイト分割送信して UNO へホスト稼働数・Load/メモリ・Zabbix 障害数・B2 バックアップ成否と夜間フラグを同期する。常駐デーモンを増やさず、LCD 3 ページ切替と RGB LED（通常時：緑＝正常・黄＝警告・赤点滅＝重大障害／夜間 `00:00〜06:00 JST`・既設ホームルーターの LED 消灯時間帯に同期：正常は完全消灯・警告/異常のみ約 1/4 の微光、EEPROM `update` 保存で 5 分 cron リセット時の起動フラッシュも抑止）を実現した。
- **Grafana リアルタイム可視化（稼働中）**：既存の `infra-dwh-postgres` に `raw.room_env_readings` と `bi_reader` 向け読取専用ビュー `mart.mart_room_env_readings`（不快指数 DI・露点温度を算出）・`mart.mart_room_env_daily`（[init_dwh_room_env.sql](../../stacks/env-sensor/init_dwh_room_env.sql)）を作成し、`env_to_zabbix.py` が 5 分ごとに Zabbix 送信と並行して追記する。Grafana へ Provisioning 9 本目のダッシュボード（[infra-room-environment.json](../../stacks/data-platform/grafana/provisioning/dashboards/json/infra-room-environment.json)・`uid: infra-room-environment-v1`・10 パネル）を配置した。
- **Ansible IaC 同期**：`host_env_sensor_enabled: true` により `dialout` グループ付与・状態ディレクトリ・5 分 cron を再現可能にした。

## 落とした案と理由

- **市販の Wi-Fi / BLE 温湿度計を新規購入する案**：追加費用と外部クラウド API / BLE 中継への依存が増える。手元のキットを USB 直結すればネットワーク面を増やさず 0 円で完結するため見送った（精度を上げたい場合は後から `BME280` 等へ差し替え可能）。
- **常駐デーモンでシリアルを開き続ける案**：温湿度ロギングと 5 分同期であれば、5 分 cron による開閉（UNO R3 の DTR リセット付き）の方がハング耐性が高く常駐メモリも消費しない。夜間リセット時の LED フラッシュも EEPROM 永続化で解消できたため常駐デーモンは見送った。
- **キット付属の 5V リレーで AC 100V 機器を電源制御する案**：ブレッドボード向けの無認証ホビー部品で感電・発火リスクが高いため不採用とした。AC 電源制御には市販の PSE 対応スマートプラグを使う。
- **I2C 変換バックパックを追加購入して LCD1602 の配線本数を減らす案**：手元キット内の 4-bit 直結（`D7`〜`D12`）だけで 0 円構築でき、`D3`〜`D6` も確保できたため追加購入を見送った。
- **LCD 更新ごとに `lcd.clear()` を呼ぶ案**：2.5 秒ごとに画面全体が点滅して視認性が落ちるため、16 桁スペース埋めの固定幅上書き（`lcd.setCursor`＋`lcd.print`）を採用した。
- **Grafana へ Zabbix 外部プラグインを導入して直接読む案**：プラグイン追加・Zabbix API トークン新規発行・コンテナ間ネットワーク拡張が必要になり攻撃面が増える。既存 `Infra DWH`（`infra-dwh-pg` / `bi_reader`）へ 5 分粒度で直接追記する方が追加秘密情報ゼロで他 8 ダッシュボードと統一できるため見送った。
- **日次 `infra-dwh-pipeline` バッチだけで取り込む案**：1 日 1 回更新では当日の室温・湿度推移をリアルタイム確認できないため、5 分 cron からの即時追記を採用した。

## 検証サマリ

- `ubuntu-desktop` での USB CDC ACM 認識・`dialout` 権限付与・`arduino-cli` ビルド/書込（Flash 約 35%・RAM 約 29%）を確認済み。
- `configure_env_monitoring.py` の初回作成および再実行冪等性（4 アイテム・4 トリガー）、`env_to_zabbix.py` の Zabbix Trapper 4 アイテム送信（`processed: 4; failed: 0`）・DWH 同時追記（`dwh: ok`）・シリアル 16 バイト分割 `SYNC`（`lcd_synced: true`）・夜間モード自動切替（`led_night_mode: true`）を確認済み。
- Grafana 9 本目ダッシュボード全 10 パネルの `bi_reader` クエリ応答（HTTP `200`）および `test_env_to_zabbix.py`（10/10 合格）を確認済み。
