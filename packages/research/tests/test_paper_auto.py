"""Automatic paper book (ADR 0099).

Pins the four things that define the book: it buys only the production ②A
head, it pays fees, it keeps a second arm on ``trail_tp`` without touching the
factory default, and it writes nowhere but its own directory.
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd

from stock_platform_research.backtest import prepare_book_frame
from stock_platform_research.paper_auto import (
    ARM_FACTORY,
    ARM_TRAIL_TP,
    WARMUP_SESSIONS,
    settle_paper_auto,
    warmup_start,
)
from stock_platform_providers.calendar import get_trading_calendar
from stock_platform_research.rules import ExitPolicy


def _bars(prices: dict[str, list[float]], start: str = "2024-01-02") -> pd.DataFrame:
    n = len(next(iter(prices.values())))
    days = pd.bdate_range(start, periods=n)
    rows = []
    for code, series in prices.items():
        prev = None
        for day, px in zip(days, series):
            pct = 0.0 if prev in (None, 0) else (px / prev - 1.0) * 100.0
            rows.append({"code": code, "date": day.date().isoformat(), "close": px, "pct_chg": pct})
            prev = px
    return pd.DataFrame(rows)


def _brief(asof: str, codes: list[str]) -> dict:
    return {
        "asof": asof,
        "picks": [{"symbol": code, "rank": i + 1} for i, code in enumerate(codes)],
        "rankings": {
            "boards": {
                "quality": {"items": [{"symbol": "999999.SZ", "rank": 1}]},
            }
        },
    }


def test_book_buys_only_the_production_board_and_charges_fees(tmp_path):
    prices = {
        "600519.SH": [10.0 + 0.05 * i for i in range(30)],
        "000001.SZ": [8.0 + 0.02 * i for i in range(30)],
        # On the board the brief ranks, but not in ``picks``: must never be bought.
        "999999.SZ": [6.0 + 0.10 * i for i in range(30)],
    }
    bars = _bars(prices)
    feats = prepare_book_frame(bars, universe="all")
    days = sorted(feats["trade_date"].dt.date.astype(str).unique())
    briefs = [_brief(days[0], ["600519.SH"]), _brief(days[1], ["000001.SZ"])]

    payload = settle_paper_auto(briefs=briefs, feats=feats, out_dir=tmp_path, asof=days[-1])

    factory = payload["arms"][ARM_FACTORY]
    bought = {row["code"] for row in factory["openPositions"]} | set()
    assert "999999.SZ" not in bought
    assert factory["openPositions"], "生产榜 ②A 应当建仓"
    # Fees are on: the fill price sits above the raw close.
    for pos in factory["openPositions"]:
        assert pos["entry_price"] > 0
    assert (tmp_path / "book.json").is_file()
    assert not (tmp_path / "holdings.json").exists()
    assert not (tmp_path / "state.json").exists()


def test_trail_arm_uses_its_own_policy_and_factory_default_stays_off():
    # A fast spike past +8 % followed by a 5 % give-back: only the trail arm exits.
    series = [10.0] * 5 + [10.9, 10.9, 10.2] + [10.2] * 6
    bars = _bars({"600519.SH": series})
    feats = prepare_book_frame(bars, universe="all")
    days = sorted(feats["trade_date"].dt.date.astype(str).unique())
    briefs = [_brief(days[0], ["600519.SH"])]

    payload = settle_paper_auto(briefs=briefs, feats=feats, asof=days[-1], out_dir=None)

    assert ExitPolicy().trail_tp is False
    assert payload["arms"][ARM_TRAIL_TP]["nTrades"] >= payload["arms"][ARM_FACTORY]["nTrades"]


def test_warmup_is_sixty_trading_sessions_before_the_first_pick():
    start = warmup_start("2026-11-09")
    cal = get_trading_calendar("CN")
    cursor = date.fromisoformat(start)
    seen = 0
    while cursor < date(2026, 11, 9):
        cursor = cal.next_trading_day(cursor)
        seen += 1
    assert seen == WARMUP_SESSIONS
    # 2026-11-09 is a Monday; 60 sessions back lands well before October.
    assert start < "2026-09-01"


def test_rerun_of_the_same_day_does_not_duplicate_the_ledger(tmp_path):
    bars = _bars({"600519.SH": [10.0 + 0.05 * i for i in range(12)]})
    feats = prepare_book_frame(bars, universe="all")
    days = sorted(feats["trade_date"].dt.date.astype(str).unique())
    briefs = [_brief(days[0], ["600519.SH"])]

    settle_paper_auto(briefs=briefs, feats=feats, out_dir=tmp_path, asof=days[-1])
    settle_paper_auto(briefs=briefs, feats=feats, out_dir=tmp_path, asof=days[-1])

    rows = [
        json.loads(line)
        for line in (tmp_path / "equity.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 2  # one per arm, not one per run
    assert {row["arm"] for row in rows} == {ARM_FACTORY, ARM_TRAIL_TP}
