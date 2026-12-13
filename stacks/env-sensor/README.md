# 室内環境センサー（Arduino UNO R3 + DHT11 + LCD1602 → Zabbix）

状態： 稼働中（第 2 段階完了：`ubuntu-desktop` USB 直結・LCD1602 3 ページ切替・RGB LED ステータス灯・Zabbix＋DWH＋Grafana 連携）

ELEGOO UNO R3 スターターキットの `UNO R3`・`DHT11` 温湿度センサー・`LCD1602`（16×2 キャラクタ液晶）を `ubuntu-desktop` へ USB ケーブル 1 本で直結し、本体液晶へのリアルタイム表示と Zabbix 8.0 LTS への集約を両立するスタック。

## 配線（DHT11 + LCD1602 4-bit 構成）

### DHT11（温湿度センサー）

| DHT11 ピン | UNO R3 / ブレッドボード | 備考 |
| --- | --- | --- |
| `S`（信号） | `DIGITAL 2` | 3 ピン基板のためプルアップ抵抗内蔵 |
| 中央（VCC） | `5V` ライン | 逆接厳禁 |
| `-`（GND） | `GND` ライン | 逆接厳禁 |

### LCD1602（4-bit モード・`LiquidCrystal(7, 8, 9, 10, 11, 12)`）

| LCD1602 ピン | 接続先 | 備考 |
| --- | --- | --- |
| `1` `VSS` | `GND` ライン | 電源 GND |
| `2` `VDD` | `5V` ライン | 電源 5V |
| `3` `V0` | `GND` ライン直結（または `10kΩ` 可変抵抗 `B103` 中央） | コントラスト調整。可変抵抗の足がブレッドボードから浮く場合は `GND` 直結（または `1kΩ〜2kΩ` 抵抗経由）が安定 |
| `4` `RS` | `DIGITAL 7` | レジスタ選択 |
| `5` `RW` | `GND` ライン | 書込専用固定 |
| `6` `E` | `DIGITAL 8` | イネーブル |
| `7`〜`10` `D0`〜`D3` | 未接続 | 4-bit モードでは不使用 |
| `11` `D4` | `DIGITAL 9` | データ 4 |
| `12` `D5` | `DIGITAL 10` | データ 5 |
| `13` `D6` | `DIGITAL 11` | データ 6 |
| `14` `D7` | `DIGITAL 12` | データ 7 |
| `15` `A` | `220Ω` 抵抗経由で `5V` ライン | バックライト陽極（抵抗必須） |
| `16` `K` | `GND` ライン | バックライト陰極 |

- 電源とシリアル通信は付属の USB Type-A ↔ USB Type-B ケーブル 1 本（USB バスパワー 5V）でまかなう
- 実行ユーザー `infra-admin` は `dialout` グループへ所属させる（`sudo usermod -aG dialout infra-admin`）
### RGB LED・押しボタン（`~D3`・`D4`・`~D5`・`~D6`）

| 部品・ピン | 接続先 | 備考 |
| --- | --- | --- |
| RGB LED `R`（左端） | `220Ω` 経由で `DIGITAL ~3` | PWM 調光 |
| RGB LED 共通カソード（最長足） | `GND` ライン | 左から 2 番目の長い足 |
| RGB LED `G`（左から 3 番目） | `220Ω` 経由で `DIGITAL ~5` | PWM 調光 |
| RGB LED `B`（右端） | `220Ω` 経由で `DIGITAL ~6` | PWM 調光 |
| タクトスイッチ（対角 2 本） | `DIGITAL 4` ↔ `GND` ライン | 内蔵プルアップ（`INPUT_PULLUP`）のため抵抗不要 |

- RGB LED 動作：通常時（`06:00〜24:00 JST`）は室温しきい値と Zabbix/B2 状態の重い方を反映（全正常＝控えめな緑 `G=32`・警告＝黄 `R=50/G=26`・重大障害/読取異常＝赤点滅 `R=75`）。夜間モード（`00:00〜06:00 JST`・既設ホームルーターの LED 消灯時間帯に同期、環境変数 `ENV_LED_NIGHT_START_HOUR` / `ENV_LED_NIGHT_END_HOUR` で変更可）は **案 A** として全正常時は完全消灯（`0`）、警告（`R=12/G=6`）・重大障害（`R=18` 点滅）のみ約 1/4 の微光とする。夜間フラグは UNO R3 の EEPROM へ状態変化時のみ保存（`EEPROM.update`・1 日最大 2 回）し、夜間 5 分 cron 時の DTR リセットでも起動セルフテストを省略して再点灯・点滅を防ぐ
- タクトスイッチ操作：押すたびに LCD 表示を 3 ページ切替（`env_to_zabbix.py` が 5 分 cron 時に `SYNC|<level>|<p1_l1>|<p1_l2>|<p2_l1>|<p2_l2>|<night>` でページ 2・3 と LED 状態・夜間フラグを送出・`{"sync":"ok","night":...}` 確認）
  - ページ 1：室温・湿度・状態（`Temp: XX.X°C` / `Hum : XX.X%  OK|WARN|HOT!|HUM!`）
  - ページ 2：稼働 Docker コンテナ数・Load・メモリ使用率・稼働日数（`DKR:25 LD:...` / `MEM:...% UP:...`）
  - ページ 3：Zabbix 未解決障害件数・最新 B2 バックアップ状態・最終同期時刻（`ZBX:0 B2:OK` / `SYNC HH:MM JST`）
- LCD 表示内容（2.5 秒おきに全 16 桁固定幅上書きでちらつき抑止）：
  - 1 行目：`Temp: 21.2°C`
  - 2 行目：`Hum : 55.0%  OK`（`>= 36°C` は `HOT!`、`>= 32°C` は `WARN`、湿度 `>= 80%` は `HUM!`）
  - 読取異常時：`DHT11 Read Error` / `Check Sensor D2`

## ファームウェア書き込み

必要ライブラリ：`DHT sensor library`・`LiquidCrystal`（`~/.local/bin/arduino-cli lib install "DHT sensor library" LiquidCrystal`）

```bash
~/.local/bin/arduino-cli compile --fqbn arduino:avr:uno stacks/env-sensor/firmware/env_sensor
~/.local/bin/arduino-cli upload -p /dev/ttyACM0 --fqbn arduino:avr:uno stacks/env-sensor/firmware/env_sensor
```

## Zabbix アイテム・トリガー登録と手動実行

```bash
python3 stacks/env-sensor/configure_env_monitoring.py
python3 stacks/env-sensor/env_to_zabbix.py --dry-run
python3 stacks/env-sensor/env_to_zabbix.py
```

登録される Trapper アイテム（対象ホスト：`ubuntu-desktop`）：

- `env.room.temperature_c`（数値 float・単位 `°C`）
- `env.room.humidity_pct`（数値 float・単位 `%`）
- `env.sensor.status`（`1 = OK` / `0 = 異常`）
- `env.sensor.message`（最終ステータス文字列）

登録されるトリガー：

- `>= 32°C` が 15 分継続：Warning（Discord＋n8n `WF01`）
- `>= 36°C` が 10 分継続：Average（Discord＋n8n `WF01`＋`WF04`）
- 湿度 `>= 80%` が 30 分継続：Warning
- 読取エラー（`status=0`）または 30 分無応答（`nodata`）：Warning

## Grafana ダッシュボードと DWH 連携（5 分リアルタイム）

`env_to_zabbix.py` は Zabbix Trapper 送信と同時に、`infra-dwh-postgres` の `raw.room_env_readings` へ 1 行ずつ冪等 INSERT する（DWH 停止時は Zabbix 送信を妨げずエラー記録のみ継続、`--skip-dwh` で無効化可）。

```bash
# 初回・DR 復元時のテーブル・BI ビュー作成（冪等）
docker exec -i infra-dwh-postgres psql -U etl_writer -d infra_dwh -v ON_ERROR_STOP=1 < stacks/env-sensor/init_dwh_room_env.sql
```

- 公開ビュー（`bi_reader` / `rag_reader` 読取専用）：`mart.mart_room_env_readings`（温度・湿度・不快指数 DI・露点温度・状態タグ）・`mart.mart_room_env_daily`（日別統計 JST）
- Grafana ダッシュボード：`https://bi.home.example.com/d/infra-room-environment-v1`（`stacks/data-platform/grafana/provisioning/dashboards/json/infra-room-environment.json`・10 パネル・5 分自動更新）

## 定期実行と状態ファイル

- cron：`*/5 * * * * /usr/bin/python3 /home/infra-admin/dev/home-infra/stacks/env-sensor/env_to_zabbix.py >> /home/infra-admin/.local/state/env-sensor/cron.log 2>&1`
- 最新値 JSON：`~/.local/state/env-sensor/latest.json`（将来の `echo-dashboard` 連携や追加ステータス表示に利用可能）

## 戻し方

1. `crontab -e` から `env_to_zabbix.py` の 1 行を削除する
2. 必要なら Zabbix UI で `env.*` の 4 アイテム・4 トリガーを無効化または削除する
3. `UNO R3` の USB ケーブルを抜く
