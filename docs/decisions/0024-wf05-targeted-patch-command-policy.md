# 端末ソフト・npm・Python の一括自動更新を行わず n8n WF05 の推奨コマンドを個別更新へ限定した

日付： サンプル時点
状態： 運用中（反映・n8n 実機 dry-run E2E 検証済み）

## 決定

Windows（`workstation-01`）・admin-laptop・開発環境（npm / Python）のソフトウェア更新について、無差別な一括自動更新を行わない運用方針を定め、n8n **`WF05`（`wf05CveDeltaPatchTriage`）** の推奨コマンド生成ルールを **「一覧確認＋対象パッケージ限定更新のみ（一括更新コマンド禁止）」** へ改修した。

1. **端末・開発環境の更新方針**
   - 自動適用してよい対象は macOS のセキュリティ対応・システムデータファイル（XProtect 等）および自己更新前提の単体アプリに限定する（`ubuntu-desktop` の定常 OS セキュリティパッチは既存の `unattended-upgrades` で継続）。
   - `winget`・Homebrew・npm・Python は一括自動更新せず、既存の **Fleet Free + `WF05`（端末ソフト）** と **GitHub Dependabot + `WF05`（リポジトリ依存）** の検知を起点に、確認・テスト通過後に個別適用する。
2. **`WF05` プロンプトおよびタイムアウト／トークン上限の改修（[wf05-cve-delta-patch-triage.json](../../stacks/n8n/workflows/wf05-cve-delta-patch-triage.json)）**
   - `Build CVE Patch Prompt` へ以下の一括更新禁止ルールと種別別コマンド形式を明記した：
     - 禁止：`winget upgrade --all` / `--include-unknown`、引数なしの `brew upgrade`、`apt full-upgrade -y`、`npm audit fix --force`、グローバル `npm`/`pip` の一括更新
     - Windows（`workstation-01`）：`winget upgrade` → `winget upgrade --id <ID>`
     - admin-laptop：`brew update && brew outdated` → `brew upgrade <formula>`
     - Ubuntu（`ubuntu-desktop`）：`sudo apt update && apt list --upgradable` → `sudo apt install --only-upgrade <pkg>`
     - npm：GitHub repo は Dependabot PR の CI 通過後マージまたは対象 repo・ツール単位で個別更新＋テスト
     - Python：隔離 `venv` / `uv` 内で `uv lock --upgrade-package <pkg>` または `python3 -m pip install --upgrade <pkg>`＋テスト
     - 上位一覧に具体名がない種別も一括更新へ逃げず、確認コマンド＋ `<対象名>` プレースホルダに留める
   - 初回 dry-run 検証時に `Sakura AI Patch Triage` が `55s` タイムアウトおよび `max_tokens: 6000`（`reasoning_tokens: 5604`）で途中切断することを確認したため、`options.timeout` を `55000` → **`120000`（120 秒）**、`max_tokens` を `6000` → **`10000`** へ引き上げた。

## 理由

- **`--include-unknown` による再インストールループと作業中断の回避**：バージョン不明扱いのアプリが毎回上書きされ、使用中アプリの強制終了や独自アップデータ（Chrome / VS Code / Discord 等）との競合を招く。
- **共有ライブラリ・仮想環境の破壊防止**：Homebrew やグローバル Python の一括更新は既存 `.venv` やローカルスクリプトを壊しやすい。
- **npm サプライチェーン攻撃リスクの低減**：公開直後の乗っ取り版を無条件に取り込むリスクを避け、Dependabot PR と CI 通過をゲートにする方が安全。
- **既存の検知経路との整合**：実運用中の [Issue #21](https://github.com/example-user/home-infra-sanitized/issues/21) では従来の `WF05` プロンプトが `winget upgrade --all`・無指定 `brew upgrade`・`sudo apt full-upgrade -y` を出力していたため、提案内容自体を運用方針と一致させた。

## 落とした案

- **`winget upgrade --all --include-unknown` や `brew upgrade` / `npm` / `pip` を定期ジョブで全自動実行する案**：破壊・再インストールループ・サプライチェーン攻撃リスクに対して、Fleet + `WF05` がある環境での追加メリットが小さいため落とした。
- **`WF05` のプロンプトを据え置き、実行時に人間が都度読み替える案**：Issue に危険な一括更新コマンドが残り誤実行の原因になるため、生成段階で禁止する方式を採用した。

## 実機検証結果

- `n8n import:workflow` → `n8n publish:workflow --id=wf05CveDeltaPatchTriage` → `docker restart n8n` を実施し、`n8n` `healthy` および全 5 ワークフロー `active = t` を確認。
- 無認証 `POST https://n8n.home.example.com/webhook/cve-triage` が `HTTP 403` を返すことを確認。
- 認証付き `dry_run: true`・`force_triage: true`・`include_baseline: true` を実行し、`HTTP 200`・`dry_run: true`・`notified: false`（GitHub / Discord 非通知）で全 3 セクションが途中切断なく生成され、`apt`（`--only-upgrade`）・`brew`（`brew upgrade <formula>`）・`winget`（`winget upgrade --id <ID>`）・`npm`（Dependabot PR＋個別更新＋テスト）・`Python`（隔離 `venv`/`uv` 個別更新＋テスト）すべてが一括更新コマンドなし・Markdown 表なしで出力されることを確認済み。
