#!/usr/bin/env python3
"""Unit tests for Discord-safe Markdown table conversion."""

from __future__ import annotations

import unittest

from common import convert_markdown_tables_for_discord


class ConvertMarkdownTablesForDiscordTest(unittest.TestCase):
    def test_two_column_table(self) -> None:
        src = (
            "## サマリ\n"
            "| 項目 | 状態 |\n"
            "| --- | --- |\n"
            "| Docker | 21 コンテナ稼働 |\n"
            "| Zabbix | 障害 0 件 |"
        )
        expected = (
            "## サマリ\n"
            "- **Docker**: 21 コンテナ稼働\n"
            "- **Zabbix**: 障害 0 件"
        )
        self.assertEqual(convert_markdown_tables_for_discord(src), expected)

    def test_multi_column_table(self) -> None:
        src = (
            "| リポジトリ | 未解決 | CRITICAL | HIGH |\n"
            "| --- | ---: | ---: | ---: |\n"
            "| example-app-repo | 116 | 2 | 60 |\n"
            "| **example-portfolio-repo** | 2 | 0 | 0 |"
        )
        expected = (
            "- **example-app-repo**: 未解決: 116 / CRITICAL: 2 / HIGH: 60\n"
            "- **example-portfolio-repo**: 未解決: 2 / CRITICAL: 0 / HIGH: 0"
        )
        self.assertEqual(convert_markdown_tables_for_discord(src), expected)

    def test_preserves_fenced_code_blocks(self) -> None:
        src = (
            "```markdown\n"
            "| col1 | col2 |\n"
            "| --- | --- |\n"
            "| a | b |\n"
            "```\n"
            "通常行 | パイプ含む"
        )
        self.assertEqual(convert_markdown_tables_for_discord(src), src)

    def test_escaped_pipe_in_cell(self) -> None:
        src = (
            "| コマンド | 説明 |\n"
            "| --- | --- |\n"
            "| `a \\| b` | パイプ連結 |"
        )
        expected = "- **`a | b`**: パイプ連結"
        self.assertEqual(convert_markdown_tables_for_discord(src), expected)

    def test_non_table_header_without_body_unchanged(self) -> None:
        src = "| 項目 | 値 |\n| --- | --- |"
        self.assertEqual(convert_markdown_tables_for_discord(src), src)


if __name__ == "__main__":
    unittest.main()
