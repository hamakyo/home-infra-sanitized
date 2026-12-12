# 台帳管理・検証スクリプト・テスト実行

## 1. 責務境界（他 repo と混ぜない）

- `example-user/home-infra-sanitized`：自宅基盤の設計・現況・構成コード・基盤依存の外部 SaaS／NHI／`.env` キー構造台帳（`data/external-services.yaml`）。
- `example-user/subscriptions`：月額・年額の有償サブスクリプション契約（金額・更新日・支払手段）の正本。`external-services.yaml` 側からは `subscription_id` で参照するだけにし、金額を二重管理しない。
- `example-user/private-sensitive-repo`：個人情報（住所・電話番号・生年月日・応募情報）。`home-infra` には一切持ち込まない。
- `example-user/agent-onboarding`：全エージェント共通のルール（`ONBOARDING.md`）とスキル配布マニフェスト（`data/skills.yaml`）。

## 2. `data/external-services.yaml` の更新と検証

`stacks/**/.env` のキーを追加・削除したとき、または外部 SaaS・NHI（PAT・API トークン・サービスアカウント等）を増減・更新したときは、必ず `data/external-services.yaml` を更新して検証する。

- 秘密値本体は禁止（キー名・権限・保管パス・用途・最小権限スコープ・失効日メタデータのみ）。
- 未確認の MFA 状態や失効日は推測で埋めず `null` を維持する。

```bash
# ローカルでのスキーマ検証・秘密値混入検査（PyYAML がない場合は uv run --with pyyaml）
uv run --with pyyaml python3 scripts/validate_external_services.py

# 単体テスト（ディレクトリ起点の discover で相対 import を解決する）
uv run --with pyyaml python3 -m unittest discover -s scripts -p 'test_*.py' -v

# ubuntu-desktop 実機での .env キー名＆0600権限ドリフト検査（秘密値は読まない）
python3 scripts/validate_external_services.py \
  --check-env-root /home/infra-admin/dev/home-infra/stacks \
  --host ubuntu-desktop
```

## 3. リポジトリ内ユニットテスト一覧

変更したスクリプトに対応するテストを必ず実行する（標準ライブラリ中心の `unittest` で構成）。

| テストファイル | 対象領域 |
|---|---|
| `scripts/test_validate_external_services.py` | `data/external-services.yaml` スキーマ・秘密値検出・`.env` ドリフト検査 |
| `scripts/test_infra_rag_mcp_bridge.py` | `infra-rag-mcp` ローカル stdio→HTTPS ブリッジ（`0600` 検査・JSON-RPC・401 処理） |
| `stacks/backup/test_cleanup_share.py` | `/mnt/files/share` ローカル `restic` 退避＆48h クリーンアップ |
| `stacks/backup/test_restore_dr.py` | `restore_dr.py` のパス検証・Tailscale IP 検証・Ansible `infra_stack_order` 一致検査 |
| `stacks/data-platform/pipeline/test_ingest_retry.py` | `infra_dwh` パイプライン HTTP リトライ・バックオフ |
| `stacks/echo-dashboard/test_build_echo_status.py` | Echo Show 5 向け最小化 `status.json` 生成 |
| `stacks/opencode/jobs/test_discord_format.py` | OpenCode 定時ジョブの Discord 出力（表禁止等） |
| `stacks/zabbix/test_audit_to_zabbix.py` | `auditd` 集計→Zabbix Trapper 送信 |
| `stacks/zabbix/test_configure_dashboard.py` | Zabbix ダッシュボード定義 |

実行例（ディレクトリ単位で `unittest discover` を実行する）：

```bash
uv run --with pyyaml python3 -m unittest discover -s scripts -p 'test_*.py' -v
python3 -m unittest discover -s stacks/backup -p 'test_*.py' -v
python3 -m unittest discover -s stacks/echo-dashboard -p 'test_*.py' -v
python3 -m unittest discover -s stacks/zabbix -p 'test_*.py' -v
```

補足：依存パッケージが必要なテスト（例：PyYAML を要する `scripts/` 配下など）は `uv run --with pyyaml` 経由で実行する。
