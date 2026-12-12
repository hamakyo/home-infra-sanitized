# GitHub Actions に秘密情報不要のオフライン CI 品質ゲートを導入した

状態： 構築済み

## 背景

`example-user/home-infra-sanitized` には `scripts/validate_external_services.py`、各スタックの単体テスト（`test_*.py`）、Docker Compose 定義（11 スタック）、Ansible IaC（6 ロール・2 プレイブック）が揃っている一方、`.github/workflows/` が未整備で、すべての検証が人間やエージェントの手動実行頼みになっていた。機能追加の速度に対して `README.md`・DR 復旧スクリプト（`restore_dr.py`）・Ansible 間の小さなドリフトが生まれ始めていたため、push / PR ごとに自動検証する軽量な品質ゲートを導入する。

## 決定内容

- **ワークフロー配置**：`.github/workflows/ci.yml` を追加し、`main` への `push`、`pull_request`、`workflow_dispatch` で自動実行する。
- **最小権限とゼロ秘密情報**：`permissions: contents: read` のみを与え、SSH 鍵・Tailscale 認証・Backblaze B2 鍵・GitHub PAT 等の秘密情報は GitHub Actions へ一切登録しない。
- **2 ジョブ構成のオフライン静的検証**：
  1. `python-and-inventory`：
     - git 追跡ファイルに `*.env.example` 以外の `.env` が混入していないことの確認
     - `python3 scripts/validate_external_services.py`（`data/external-services.yaml` のスキーマ検証・クロスチェック・秘密値パターン検査）
     - 全追跡 `*.py` の `py_compile` 構文チェック
     - `scripts/`・`stacks/` 配下の全 `test_*.py` ディレクトリ動的検出＋`unittest discover` 実行（DR `restore_dr.py` と Ansible `infra_stack_order` のスタック順一致テスト `stacks/backup/test_restore_dr.py` を含む）
  2. `compose-and-ansible`：
     - 全 `stacks/*/compose.yaml` に対し、各 `.env.example` の空値キーへダミー値を埋めた一時ファイルを使って `docker compose --env-file <tmp> -f <compose.yaml> config --quiet` を実行（Compose 構文と `.env.example` の必須変数網羅を同時検証）
     - `ansible-playbook site.yml --syntax-check` および `playbooks/health_check.yml --syntax-check`

## 落とした案と理由

1. **案 B：`AGENTS.md` / `home-infra-ops` スキル上の手動チェック運用を続ける案**
   - 実施漏れやテストの実行ディレクトリ指定ミスを仕組みで防げず、ドリフト再発の歯止めにならないため不採用。
2. **案 C：`ubuntu-desktop` へ GitHub Actions の self-hosted runner を常駐させて実機疎通まで自動実行する案**
   - `ubuntu-desktop` は RAM 11.6 GiB で既に 21+ コンテナが稼働しており余力が乏しいうえ、CI ランナーからホスト実環境・秘密 `.env` へ到達できる攻撃面が増えるため不採用。
3. **案 D：CI 内で全カスタム Docker イメージのビルドや `dbt` 実稼働テストまで行う案**
   - 外部レジストリ・ビルド時間・メンテナンスコストが大きく、自宅基盤の構成リポジトリに対して過剰なため見送り、高速・決定的な静的検証と標準ライブラリ中心の単体テストに絞った。

## 検証結果

- ローカルで以下を全件実行し PASS を確認：
  - `validate_external_services.py`（`services=11, nhis=16, env_files=14, env_keys=91`）
  - 全 12 本の単体テスト（`scripts/`・`stacks/backup/`・`stacks/data-platform/pipeline/`・`stacks/echo-dashboard/`・`stacks/opencode/jobs/`・`stacks/portal/`・`stacks/zabbix/`）
  - 全 11 スタックの `docker compose config --quiet`
  - Ansible `site.yml` / `playbooks/health_check.yml` `--syntax-check`
- push 後に GitHub Actions 上での初回実行結果を確認する。

## 関連ファイル

- [.github/workflows/ci.yml](../../.github/workflows/ci.yml)
- [scripts/validate_external_services.py](../../scripts/validate_external_services.py)
- [stacks/backup/test_restore_dr.py](../../stacks/backup/test_restore_dr.py)
