# 外部 SaaS・NHI 台帳を GitHub YAML 正本で 2 層分離管理し専用ツール追加を見送った

状態： 決定済み（：Step 2 の正本・検証基盤まで実装済み／Step 3 の DWH・n8n 連携は次段階）

## 背景

自宅基盤はセルフホスト群に加えて Cloudflare・Tailscale・Backblaze B2・GitHub・GitLab.com・Jamf Now（APNs）・さくらの AI Engine・Discord といった複数の外部 SaaS と 16 件の NHI（PAT・API キー・S3 鍵・Webhook・APNs 証明書・ノード鍵）に依存している。一方で、既存の `example-user/subscriptions` は個人の有償定額契約専用（現況 0 件）であり、無償枠の重要インフラ依存サービスやトークン期限・`.env` キー構成を横断管理する正本が存在しなかった。

## 決定内容

1. **2 層の GitHub YAML 正本へ責務分離する**
   - **層 A（有償・トライアル契約）**：既存の `example-user/subscriptions`（`data/subscriptions.yaml`）をそのまま維持し、`https://portal.home.example.com` の編集 UI を活用する。
   - **層 B（外部 SaaS・NHI・`.env` キー構造）**：`example-user/home-infra-sanitized` に [`data/external-services.yaml`](../../data/external-services.yaml) を新設し、サービス依存（Tier 1〜3）・認証ポスチャ（Passkey / MFA / 外部金庫参照）・NHI ライフサイクル（保管場所・スコープ・発行日・失効日・ローテーション方針）・ホスト `.env` のキー名分類を一体管理する。有償サービスとは `subscription_id`（`sub-XXX`）で疎結合に参照する。
2. **秘密情報の非保持と自動ドリフト検査をスクリプトで強制する**
   - [`scripts/validate_external_services.py`](../../scripts/validate_external_services.py) を整備し、未知キー・重複 ID・外部キー不整合・`nhis[].storage.env_keys` と `env_files[].keys` の双方向不整合・実トークンパターン（GitHub/GitLab PAT・Discord Webhook URL・AWS 鍵・PEM 秘密鍵）の誤混入を機械検査する。
   - `--check-env-root` オプションにより、ホスト上の `stacks/**/.env` から**キー名とパーミッション（`0600`）のみ**を読み取り（値は一切読まない）、台帳未登録キー（Shadow NHI 候補）と権限逸脱を検知できる構造とした。
3. **未確認項目は推測で埋めない**
   - 各外部 SaaS の MFA 設定実態や Fine-grained PAT・APNs 証明書の正確な失効日（`expires_at`）は管理画面で直接確認できるまで `null` とし、Step 1〜3 の運用の中で実測値へ更新する。

## 落とした案と理由

1. **案 B：Wallos などのセルフホスト型サブスク管理アプリを新規常駐させる案**
   - SQLite を正本にする別アプリが増え、`docs/database-policy.md` の「全 dataset は GitHub YAML 正本、痛みが出るまで DB 化しない」方針と二重管理になる。
   - すでに `portal.home.example.com` に `subscriptions` の直接編集 UI と通貨別月額換算が稼働しており機能が重複するうえ、NHI や `.env` ドリフト検知の要件も満たせないため不採用。
2. **案 C：NetBox のカスタムフィールドへ外部 SaaS 契約や PAT 期限まで集約する案**
   - NetBox は物理機器・IP・ホスト（DCIM/IPAM）の正本として最適化されており、認証ポスチャ・トークン有効期限・`.env` キー分類まで詰め込むとカスタムフィールド管理が肥大化し、Git の PR・差分レビューや `home-infra` の ADR 運用と噛み合いにくいため不採用。
3. **案 D：`example-user/subscriptions` へ無料インフラ SaaS と NHI をすべて混載する案**
   - `example-user/subscriptions` は個人家計・定額契約（月額換算・解約判断）の台帳であり、インフラ固有の `.env` パス・スタック依存・APNs 証明書・PAT スコープを混ぜるとスキーマとボット責務（サブスク管理担当 vs インフラ管理担当）が濁るため不採用。

## 検証結果（実測）

- `scripts/validate_external_services.py`：`OK`（`services=11`, `nhis=16`, `env_files=14`, `env_keys=91`、秘密値パターン検出 0 件）
- 単体テスト `scripts/test_validate_external_services.py`：8/8 合格（未知キー・重複 ID・外部キー不整合・双方向不整合・日付逆転・秘密値検知・`.env` Shadow NHI／権限逸脱検知）
- `ubuntu-desktop` 実機読み取り専用照合（`/home/infra-admin/dev/home-infra/stacks`）：全 13 個の `stacks/**/.env` がすべて `0600` かつキー名ドリフト 0 件（Shadow NHI 0 件）を確認

## 関連ファイル

- 正本 YAML：[`data/external-services.yaml`](../../data/external-services.yaml)
- 検証スクリプト・単体テスト：[`scripts/validate_external_services.py`](../../scripts/validate_external_services.py)・[`scripts/test_validate_external_services.py`](../../scripts/test_validate_external_services.py)
- 設計・現況ドキュメント：[`docs/external-services-design.md`](../external-services-design.md)
