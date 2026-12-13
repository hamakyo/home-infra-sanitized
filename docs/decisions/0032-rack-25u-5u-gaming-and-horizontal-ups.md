# ADR-0032 25U ラックに新メイン 5U ゲーミング PC を同居させ CP750PFCLCD JP を左側面下・横置きで維持する

状態： 決定（未購入・未構築）

## 背景

[ADR-0028](0028-rack-25u-and-workstation-proxmox-migration.md) で 25U ラック（`StarTech.com 4POSTRACK25U`）へ `workstation-01` 移設 4U Proxmox 検証機・`ubuntu-desktop`・本番 NAS・Yamaha NW 機器・UPS を集約する方針を策定したあと、将来導入する新メイン Windows ゲーミング PC（5U ラックマウントケース想定）も同一 25U ラック内へ同居させたい要件が生じた。

既存の UPS 候補 `CyberPower CP750PFCLCD JP`（[ADR-0014](0014-ups-cyberpower-cp750pfclcd-jp.md)）を縦置き（高さ `246 mm`・棚板込み 6U）のままにすると 5U ゲーミング PC 追加時に 25U を超過（27U）するため、専用ラックマウント UPS へ切り替えるべきか、横置きで収めるべきか、さらに 5U ゲーミング PC の電源を UPS へ繋ぐべきかを判断する必要があった。

## 決定したこと

1. **UPS は既存候補 `CyberPower CP750PFCLCD JP` を維持し、公式対応の「左側面下・横置き」（1U 耐荷重棚板込み 3U）で最下段 1U–3U へ設置する**
   - 公式仕様上「左側面を下にした横置き」が正式対応しており（右側面下は通気口閉塞のため厳禁）、高さが `100 mm`（棚板込み 3U）へ圧縮されて縦置き比 **3U** を節約できる。
   - ファンレス静音・保護 5 口・`525W`・純粋正弦波・`NUT` / UGOS Pro 互換・約 2.7 万円（交換バッテリー `RBP0053` 約 1.1〜1.3 万円）の強みをそのまま維持する。
2. **新メイン 5U ゲーミング PC を 4U–8U に同居させ、電源を UPS 非保護系統へ完全分離する**
   - ケース候補は SilverStone `RM51` / `RM52`（5U・高さ 220 mm・CPU クーラー最大 181 mm［リテーナーなし 192 mm］・GPU 長 455〜512 mm・360 mm 簡易水冷対応）＋純正スライドレール `RMS05-22`（柱間 `595〜936 mm`）を基準とする。
   - 5U ゲーミング PC は壁コンセントまたはサージ保護専用 PDU へ直結し、`CP750PFCLCD JP` の保護口は常時稼働 4 系統（`ubuntu-desktop`・4U Proxmox・本番 NAS・NW 機器、常時合計 100〜175W 目安）専用とする。
3. **ラック柱間奥行を `650〜720 mm` とし、正面 25U 実装＋電源・配線系統の複合図を正本化する**
   - 4U 用レール `RMS06-22`（`570〜731 mm`）と 5U 用レール `RMS05-22`（`595〜936 mm`）の両立範囲 `595〜731 mm` から、公差余裕を見た `650〜720 mm` を推奨とする。
   - Yamaha `RTX830`＋`SWX2210-8G` は純正 1U マウントキット `YMO-RACK1U` で並列固定（24U）する想定とし、全 23U 占有・空き 2U（21U–22U）の複合構成図を [`docs/diagrams/rack-25u.{html,png}`](../diagrams/rack-25u.html) として整備する。

## 落とした案と理由

1. **案 A：専用 1U / 2U ラックマウント UPS を新規選定する案**
   - **オムロン `BY50FW`＋ラック取付金具 `BYP50R`**（2U・正弦波・ファンレス・計約 5.0〜6.5 万円）：静音性は優秀だが、出力 `300W`・保護 **3 口** のみでサーバー 2 台＋NAS＋NW 機器の同時保護には余裕が狭く、UGOS Pro 公式対応外のため見送った。
   - **CyberPower `PR1000LCDRT1U JP`**（1U・750W・約 7.6〜9.2 万円）・**APC `SMT750RMJ1U`**（1U・525W・新品約 7.5〜11 万円・奥行 `661 mm`）・**オムロン `BN75R`**（2U・680W・約 9 万円〜）：いずれも本体と交換バッテリー（例：`RBP0112` 約 4.2 万円）が高額なうえ冷却ファンを備えるため、遮音パネルのない居室オープンフレーム設置では騒音とコストが合わないため見送った。
   - **安価な 1U 機（CyberPower `OR500LCDRM1U` / `OR750LCDRM1U` 並行輸入 3〜5 万円帯・オムロン `BX50F` 等）**：擬似正弦波／矩形波出力や北米 120V 仕様により、アクティブ PFC 電源搭載 PC・NAS の停電切替時に強制断を起こすリスクがあるため除外した。
2. **案 B：`CP750PFCLCD JP` を縦置き（6U）のまま 5U ゲーミング PC を同居させる案**
   - 棚板を分けると 27U となって 25U に収まらず、UPS と NAS を 1 枚の棚板へ横並びにしても幅計 424 mm（横置き時）または余白圧迫で排熱・取り回しが窮屈になるため不採用とした。なお「右側面を下にした横置き」は通気口閉塞を招くため禁止とする。
3. **案 C：5U ゲーミング PC も `CP750PFCLCD JP`（525W）のバッテリー保護口へ接続する案**
   - ゲーム高負荷時に 400〜700W 級を消費し、常時稼働基盤と合算すると 525W 上限を超えて過負荷遮断する恐れがあるため不採用とした（ゲーミング PC 自体を停電保護したい場合は専用の大容量 UPS を別途設ける）。

## 検証結果

未実施（構想・設計段階）。実機導入前に以下を検証する。

- 居室の設置予定コンセント（100V / 15A）がエアコン等の大電力家電と別ブレーカー系統であることを確認する
- 5U ゲーミング PC の確定ケース型番・GPU 構成と、ラックからデスクまでの DisplayPort / HDMI・USB 配線長を実測する
- `CP750PFCLCD JP` 購入後、左側面を下にした横置き時に通気口が塞がれていないことと、耐荷重 1U 棚板への固定安定性を確認する

## 関連ファイル

- 設計書：[`docs/rack-and-proxmox-plan.md`](../rack-and-proxmox-plan.md)
- 構成図：[`docs/diagrams/rack-25u.html`](../diagrams/rack-25u.html) / [`docs/diagrams/rack-25u.png`](../diagrams/rack-25u.png)
- 関連決定記録：[`docs/decisions/0028-rack-25u-and-workstation-proxmox-migration.md`](0028-rack-25u-and-workstation-proxmox-migration.md)
- UPS 選定記録：[`docs/decisions/0014-ups-cyberpower-cp750pfclcd-jp.md`](0014-ups-cyberpower-cp750pfclcd-jp.md)
- 目次：[`README.md`](../../README.md)
