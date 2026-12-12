# home-infra の肥大化対策としてリポジトリ専用スキル home-infra-ops を先に整備し新規 MCP の別立ては見送った

状態： 運用中（正本整備・端末 9 ターゲット配布・`agent-onboarding` 登録済み）

## 背景

`example-user/home-infra-sanitized` は `docs/`（設計・現況 17 本・ADR 32 本・構成図 14 ファイル）、`stacks/`（179 ファイル）、`ansible/`（33 ファイル）、`data/`、`scripts/` を合わせて 281 ファイル規模まで成長した。AI エージェントが作業するたびにリポジトリ全体を辿るとコンテキスト消費が増え、構成図の巨大 base64 行の丸読み回避や `data/external-services.yaml` 検証、ADR 形式、`README.md` 同期、実機反映時の承認ゲートといった定型規約の見落としが起きやすくなっていた。

一方で `ubuntu-desktop` 上には既に Read-Only MCP サーバー `infra-rag-mcp`（`stacks/data-platform/rag_mcp/server.py`）が稼働しており、RAG 横断検索と DWH・脆弱性差分の取得ツール 3 本を提供している。

## 決定内容

1. **Step 1 としてリポジトリ専用スキル `skills/home-infra-ops/` を本 repo 内に正本配置する**
   - `skills/home-infra-ops/SKILL.md` を薄い入口・地図・不変ルールに留め、詳細手順は以下の 3 ファイルへオンデマンド分割（Progressive Disclosure）した。
     - `references/docs-and-adr.md`（文書状態ラベル・ADR 形式・構成図 base64 回避・`README.md` 同期）
     - `references/inventory-and-validation.md`（責務境界・`data/external-services.yaml` 検証・11 本の単体テスト一覧）
     - `references/host-and-stacks-ops.md`（`ubuntu-desktop` 稼働スタック一覧・cron・Ansible 読み取り確認・承認ゲート・既存 `infra-rag-mcp` の位置づけ）
   - 端末側の配布設定は、ローカル正本（`~/dev/home-infra/skills/home-infra-ops`）から admin-laptop 上の 9 ターゲット（`agents`・`gemini`・`claude`・`codex`・`cursor`・`opencode`・`copilot`・`orca-coordinator`・`orca-home-infra`）へ symlink 配布し、`example-user/agent-onboarding` の `data/skills.yaml`（`repo_scoped`）へ登録済み（`<commit>`）。
2. **MCP は新規作成せず、必要時に既存 `infra-rag-mcp` を拡張する方針（Step 2 候補）へ分離する**
   - 手元エージェントからの横断検索や DWH ライブ指標参照の頻度が高まった段階で、既存 `infra-rag-mcp` を Tailscale 閉域（Caddy＋既存 Bearer 認証）で手元へ開放し、必要なら Read-Only ツールを追加する。
   - ファイル編集・Ansible 実行・Docker 操作などの状態変更系は MCP 化せず、承認とコマンド可視性を保てる既存 CLI・スクリプトのまま維持する。

## 落とした案と理由

1. **案 B：`home-infra` 向けに新規の独立 MCP サーバーをゼロから構築する案**
   - 既存の `infra-rag-mcp`（pgvector ハイブリッド検索・PII/秘密情報マスキング・`rag_reader` 最小権限）と責務が重複し、保守対象と認証・攻撃面を無用に増やす。静的な作業規約やファイル地図の参照には MCP サーバーを常駐させる必要がないため不採用。
2. **案 C：全運用手順と落とし穴を `AGENTS.md` へ直接書き足す案**
   - `AGENTS.md` は毎ターン常時読み込まれる入口であり、手順やコマンド一覧を詰め込むと無関係な作業でもコンテキストを圧迫する。入口は薄く保ち、詳細手順はスキル＋`references/` へ分離する方が効率が良いため不採用。
3. **案 D：スキル実体を `example-user/agent-onboarding/skills/` へ同梱する案**
   - スタック構成・テスト・cron・検証スクリプトの変更は本 repo で完結するため、スキル実体を別 repo へ置くと二重管理とドリフトを招く。`ai-work-shorts-remotion` と同様に専用 repo 側を正本（`repo_scoped`）とする方針を選んだ。

## 検証結果

- `skills/home-infra-ops/SKILL.md` と `references/` 3 ファイル内の相対パス・スクリプトパス・テストファイル名がリポジトリ実体と完全一致することを確認
- `scripts/validate_external_services.py` および `scripts/test_validate_external_services.py` の合格を確認
- 秘密値・個人情報（`example-user/private-sensitive-repo` 領域）の混入がないことを確認
- admin-laptop 上の 9 ターゲットすべてで `home-infra-ops/SKILL.md` への symlink 解決と `agent-onboarding` 側 `scripts/sync_skills.py --validate` / `--check` 合格を確認

## 関連ファイル

- スキル本体：[`skills/home-infra-ops/SKILL.md`](../../skills/home-infra-ops/SKILL.md)
- リファレンス：[`docs-and-adr.md`](../../skills/home-infra-ops/references/docs-and-adr.md)・[`inventory-and-validation.md`](../../skills/home-infra-ops/references/inventory-and-validation.md)・[`host-and-stacks-ops.md`](../../skills/home-infra-ops/references/host-and-stacks-ops.md)
- 既存 Read-Only MCP：[`stacks/data-platform/rag_mcp/server.py`](../../stacks/data-platform/rag_mcp/server.py)
- 運用ルール入口：[`AGENTS.md`](../../AGENTS.md)
