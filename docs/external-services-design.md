# 外部 SaaS・NHI（Non-Human Identity）管理の設計

状態： 構築済み（Step 2 完了：`data/external-services.yaml` 正本［外部 SaaS 11 件・NHI 16 件・`.env` 14 ファイル / 91 キー］と検証スクリプト・実機 `.env` キー名ドリフト 0 件確認済み／Step 1 の有償契約登録と外部金庫採否・Step 3 の DWH/n8n 自動連携は未実施）

自宅基盤が依存する外部 SaaS・公開フィード・API トークン／証明書（NHI）・ホスト `.env` キー構造を Git 正本で一元管理し、認証ポスチャ確認・期限切れ防止・Shadow NHI（台帳未登録キー）検知へ繋ぐ設計。選定経緯は [サンプル時点 外部 SaaS・NHI 台帳を GitHub YAML 正本で 2 層分離管理し専用ツール追加を見送った](decisions/0026-external-services-and-nhi-inventory.md) を参照。

※ 秘密情報（API キー・PAT・パスワード・Webhook URL の実値）は一切記録しない。記録するのはサービス・スコープ・保管場所パス・キー名・確認済み日付のみ。未確認の MFA 状態・発行日・有効期限は推測で埋めず `null` を維持する。

## 責務分離（2 層正本モデル）

契約コストの台帳と、自宅基盤が依存する外部サービス・NHI の台帳を責務別に分離し、二重管理を防ぐ。

| 層 | 正本 | 扱う対象 | 主な用途 |
| --- | --- | --- | --- |
| **層 A：個人課金・サブスク** | `example-user/subscriptions`（`data/subscriptions.yaml`） | 有償・トライアル中の定額課金サービス | 月額換算・次回請求日・更新／解約判断（`portal.home.example.com` から直接編集可能） |
| **層 B：外部 SaaS・NHI・`.env` 構造** | `example-user/home-infra-sanitized`（[`data/external-services.yaml`](../data/external-services.yaml)） | 無償枠・従量課金を含む基盤依存の外部 SaaS、PAT・API キー・Webhook・APNs 証明書・Tailscale ノード鍵、ホスト上の `.env` キー分類 | 障害影響範囲（Tier 1〜3）の把握、認証ポスチャ追跡、期限切れ防止、Shadow NHI（未登録キー）の自動検知 |

有償かつ基盤依存のサービスが生じた場合は、層 A の `sub-XXX` を層 B の `services[].subscription_id` から参照し、金額や請求日を層 B に重複記載しない。

## スキーマ構成（`data/external-services.yaml`）

`schema_version: 1` の 3 セクションで構成し、[`scripts/validate_external_services.py`](../scripts/validate_external_services.py) で未知キー・重複 ID・外部キー不整合・秘密値パターン混入を検証する。

### 1. `services`（外部 SaaS・外部フィード）

- `id`：`svc-<slug>` の安定 ID（再利用禁止）
- `category`：`dns_tls` / `network` / `backup_storage` / `vcs` / `mdm` / `ai_llm` / `notification` / `threat_intel` / `identity_vault` / `other`
- `criticality`：`tier1`（基盤停止・復旧不能に直結）／`tier2`（監視・自動化・複製・MDM が停止）／`tier3`（参照フィード）
- `billing_model`：`free` / `freemium` / `usage_based` / `paid`（有償時は `subscription_id` に `sub-XXX` を紐づけ）
- `auth_posture`：`login_method`（`passkey` / `sso` / `password_mfa` / `password_only` / `none` / `unverified`）・`mfa_enabled`・`vault_ref`・`verified_at`
- `dependencies`：依存する内部スタックまたはホスト名
- `manage_url` / `docs_refs`：管理画面 URL と関連設計書

### 2. `nhis`（Non-Human Identity）

- `id`：`nhi-<slug>` の安定 ID（再利用禁止）
- `service_id`：`services[].id` への外部キー
- `kind`：`api_token` / `api_key` / `fine_grained_pat` / `pat` / `s3_key_pair` / `webhook` / `apns_certificate` / `node_key` / `cli_token` / `oauth_app` / `ssh_key`
- `storage`：`host`・`path`・`env_keys`（`.env` 由来でない場合は `[]`）・`vault_ref`
- `issued_at` / `expires_at`：`YYYY-MM-DD` または `null`（未確認なら空欄）
- `rotation_policy`：`expiry_tracked` / `annual_required` / `periodic_review` / `on_compromise` / `none_key_expiry_disabled`

### 3. `env_files`（ホスト `.env` キー分類・ドリフト基準）

- ホストごとの `.env` ファイルパス・期待パーミッション（`0600`）・B2 バックアップ有無・全キー名の分類（`external_nhi` / `internal_secret` / `config`）を持つ
- `external_nhi` に分類されたキーは `nhi_id` を必須とし、`nhis[].storage.env_keys` と双方向一致を検証する
- 検証スクリプトの `--check-env-root` は実機の `.env` から**キー名とパーミッションだけ**を読み取り（値は一切読まない）、未登録ファイル・未登録キー（Shadow NHI 候補）・パーミッション逸脱をエラーで検知する

## 現況（実機棚卸し結果）

- **外部 SaaS・フィード**：11 件（Tier 1：Cloudflare / Let's Encrypt / Tailscale / Backblaze B2 / GitHub、Tier 2：GitLab.com / Jamf Now / Apple Push Certificates Portal / さくらの AI Engine / Discord、Tier 3：CISA KEV・FIRST EPSS）
- **外部 NHI**：16 件（`.env` 保管 10 件、`n8n_app` / Zabbix DB 保管 3 件、`/home/infra-admin/.config/gh/hosts.yml` 1 件、Tailscale ノード鍵 1 件、Jamf Now APNs 証明書 1 件）
- **`.env` ファイル**：14 ファイル / 91 キー（`ubuntu-desktop` `stacks/**/.env` 13 ファイル＋`admin-laptop` `~/.config/home-infra/ansible-netbox.env` 1 ファイル、全ファイル `0600` 確認済み）
- **実機ドリフト検証**：`ubuntu-desktop` の `/home/infra-admin/dev/home-infra/stacks` に対して `validate_external_services.py --check-env-root` を実行し、未登録 `.env`・未登録キー・権限逸脱すべて **0 件**を確認

## 検証コマンドと運用ルール

```bash
# YAML スキーマ・双方向整合・秘密値パターン検査
python3 scripts/validate_external_services.py

# 単体テスト（8 ケース）
python3 -m unittest discover -s scripts -p 'test_*.py' -v

# ubuntu-desktop 上での実機 .env キー名ドリフト検査（値は読まない）
python3 scripts/validate_external_services.py \
  --check-env-root /home/infra-admin/dev/home-infra/stacks \
  --host ubuntu-desktop
```

- 新規スタックや `.env` キー・PAT・Webhook を追加した際は、同コミットで `data/external-services.yaml` を更新し `validate_external_services.py` を通す
- 外部サービスの MFA 状態・PAT 有効期限・APNs 証明書有効期限を管理画面で確認できたら、`verified_at`・`mfa_enabled`・`expires_at` を順次埋める

## 段階導入と未実施事項

1. **Step 1（オーナー確認・入力待ち）**
   - `example-user/subscriptions`（`portal.home.example.com` 経由可）へ現行の有償・トライアル契約を登録する
   - 保留中の外部パスワードマネージャ（[docs/identity-design.md](identity-design.md) の 1Password 採否）を決め、各サービスの `vault_ref` と `auth_posture` を確定する
2. **Step 2（完了・サンプル時点）**
   - `data/external-services.yaml` の整備、実機 `.env` キー名棚卸し、`scripts/validate_external_services.py`＋単体テスト、設計書・ADR・`README.md` 同期
3. **Step 3（次段階・未構築）**
   - `infra_dwh`（`dlt`＋`dbt`）へ `subscriptions.yaml` と `external-services.yaml` およびホスト `.env` キー名スナップショットを日次取り込み
   - Grafana に固定費＋AI クォータ＋認証ポスチャ＋期限切れ接近 NHI パネルを追加
   - `n8n`（WF06 相当）で更新 14 日前／3 日前の Discord 通知、PAT・APNs 失効 30 日前／7 日前の GitHub Issue 起票、四半期棚卸し Issue 起票を自動化
