"""Unit tests for deterministic summary tool behavior."""

from __future__ import annotations

import pytest

from app.domain.arcade.tools.summary_tool import SummaryTool
from app.protocol.messages import RouteSummaryDto


def test_summary_tool_returns_deterministic_zero_result_text() -> None:
    text = SummaryTool().summarize_search(keyword="unknown", total=0, shops=[])
    assert text == "未找到匹配“unknown”的机厅，请尝试其他关键词或区域。"


def test_summary_tool_returns_preview_for_search_results() -> None:
    text = SummaryTool().summarize_search(
        keyword="maimai",
        total=3,
        shops=[{"name": "A", "city_name": "Shanghai"}, {"name": "B", "city_name": "Shanghai"}],
    )
    assert "共找到 3 家机厅。" in text
    assert "A(Shanghai)" in text and "B(Shanghai)" in text


@pytest.mark.parametrize(
    ("keyword", "total", "title", "qty", "expected_snippet"),
    [
        ("maimai", 12, "maimai", 3, "3台"),
        ("sdvx", 2, "SOUND VOLTEX EXCEED GEAR", 5, "5台"),
    ],
    ids=["direct-title", "alias-matching"],
)
def test_summary_tool_title_quantity_sorting_and_aliases(
    keyword: str, total: int, title: str, qty: int, expected_snippet: str
) -> None:
    text = SummaryTool().summarize_search(
        keyword=keyword,
        total=total,
        shops=[
            {"name": "A", "city_name": "Shanghai", "arcades": [{"title_name": title, "quantity": qty}]},
            {"name": "B", "city_name": "Shanghai", "arcades": [{"title_name": "maimai DX", "quantity": 2}]},
        ],
        sort_by="title_quantity",
        sort_order="desc",
        sort_title_name=keyword,
    )
    assert f"共找到 {total} 家机厅" in text
    assert expected_snippet in text


def test_summary_tool_returns_deterministic_navigation_text() -> None:
    text = SummaryTool().summarize_navigation(
        "Foo Arcade",
        RouteSummaryDto(
            provider="amap",
            mode="walking",
            distance_m=820,
            duration_s=630,
            hint="从 2 号口出站后直行。",
        ),
    )
    assert text == "前往Foo Arcade：步行820米，约10分钟。 从 2 号口出站后直行。"
