---
name: home-infra-ops
description: Navigate, update, validate, and safely operate example-user/home-infra-sanitized (docs, ADRs, stack-diagram HTML/PNG, data/external-services.yaml, Ansible, and ubuntu-desktop Docker/cron stacks). Use whenever editing home-infra documents or ADRs, auditing .env/NHI drift, regenerating architecture diagrams, running unit tests, or planning/applying ubuntu-desktop host and stack changes.
---

# home-infra-ops

`example-user/home-infra-sanitized`（281 ファイル規模）を迷わず安全に保守・運用するためのリポジトリ専用スキル。詳細手順は必要なものだけ `references/` から読む。

## 必須の前提（読む順番と不変ルール）

1. 読む順番：`example-user/agent-onboarding` の `ONBOARDING.md` → 本 repo の `AGENTS.md` → 本スキルと該当 `references/` → タスク指示。
2. **設計と現況を混同しない**：`docs/target-architecture.md` や未購入機器（NAS・Yamaha 3 台・UPS）を稼働中として書かない。各文書の先頭 `状態：` を正とする。
3. **秘密値を一切書かない**：パスワード・API キー・トークン値はチャット・コミット・YAML・ログに残さない。記録するのは保管場所とキー名のみ。
4. **承認ゲート**：機器設定・常駐サービス・ネットワーク・ファイアウォール・cron・外部公開・課金 API・他 repo 更新を伴う変更は、事前に目的・対象・影響・戻し方を示して明示承認を得る。
5. **巨大 base64 HTML を丸読みしない**：`docs/diagrams/*.html` には巨大な `data:font/woff2;base64` 行が含まれるため、`read_file` / `view_file` で先頭から丸読みせずスクリプトで base64 行を除外して扱う。
6. **Discord 出力の表禁止**：Discord 通知やボット返信では Markdown 表（`| ... |`）を使わず見出しと箇条書きで書く。
7. **push 報告**：リモートへ push したときは、変更した主なファイルの GitHub `blob` URL または `commit` URL を必ず添える。

## リポジトリ地図

| パス | 役割 | 補足 |
|---|---|---|
| `AGENTS.md` | 本 repo の正本定義と禁止事項 | 常に最優先 |
| `README.md` | 目次・全体像・現況の要約 | 詳細設計は書かず `docs/` へ逃がす |
| `docs/*.md` | 1 ドキュメント 1 トピックの設計・現況・方針（17 本） | 先頭に `状態：` を明記 |
| `docs/decisions/` | ADR（意思決定記録、`YYYY-MM-DD-<slug>.md`） | 採用案＋落とした案と理由を必須記載 |
| `docs/diagrams/` | `caru-ini/stack-diagram` 出力の HTML とライト PNG | ダーク PNG は生成しない |
| `data/external-services.yaml` | 外部 SaaS・NHI・`.env` キー構造台帳 | 秘密値非保持・検証スクリプト必須 |
| `scripts/` | 台帳検証・ドリフト検査スクリプトとテスト | `validate_external_services.py` 等 |
| `ansible/` | `ubuntu-desktop` ホスト IaC（6 ロール＋デュアルインベントリ） | 平時は NetBox 動的、DR 時は静的 |
| `stacks/` | 常駐コンテナ・cron ジョブ・設定スクリプト群（14 スタック） | 実機パスは `/home/infra-admin/dev/home-infra/stacks` |

## タスク別リファレンス索引

目的に合うファイルだけを読む。

- **設計書・現況・ADR・構成図・`README.md` を更新するとき**
  → `references/docs-and-adr.md`
- **`data/external-services.yaml`・`.env` ドリフト検査・単体テストを扱うとき**
  → `references/inventory-and-validation.md`
- **`ubuntu-desktop` の稼働サービス・Ansible・cron・バックアップ・実機反映を扱うとき**
  → `references/host-and-stacks-ops.md`

## 変更完了前の標準チェック

1. `docs/`・`docs/decisions/`・`data/`・`stacks/` を変えたら、目次や現況要約の変化に合わせて `README.md` を同期したか。
2. `data/external-services.yaml` や `.env` キー構成を変えたら、`python3 scripts/validate_external_services.py` を通したか。
3. 編集したスクリプトに対応する `test_*.py` を実行し、全件 PASS を確認したか。
4. 実機へ反映した場合は、`ansible/playbooks/health_check.yml` 等の読み取り検証および対象サービスの疎通・冪等性を実測したか。
5. `git diff` に秘密情報・個人情報（`example-user/private-sensitive-repo` 領域）・未検証の推測値が紛れていないか。
