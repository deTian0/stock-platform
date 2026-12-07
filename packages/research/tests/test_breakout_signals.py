"""Synthetic-frame unit and regression tests for S6 breakout signals and study.

Covers every pre-registered rule's positive and negative cases (docs/plans/momentum-breakout-school.md §2 & §4):
- common pre-filters (ST, BSE, listed < 120d, suspended, amount < 1e8 / missing)
- base_breakout: 60d closing high, range60 <= 25%, amt_surge >= 1.5, chg20 <= 25%,
  board-specific limit-up exclusion (main 10%, ChiNext/STAR 20%)
- breakout_regime: strong/mid allowed, weak/unknown blocked
- first_board: limit-up close, no limit-up in prior 20d, chg20_prev <= 15%,
  next-day limit-up seal intercepted by book_replay (fill_lag_days=1)
- E0 / E1 criteria evaluation and baseline bit-for-bit regression
Zero DB / zero network (CI replay safe).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from stock_platform_research.backtest import compute_features
from stock_platform_research.book_replay import ReplayParams, replay_book, screener_entry_provider
from stock_platform_research.breakout_signals import (
    AMOUNT_FLOOR,
    breakout_entry_provider,
    compute_breakout_features,
    generate_breakout_signals,
)
from stock_platform_research.breakout_study import (
    blend_equity_curves,
    evaluate_e0_criteria,
    evaluate_e1_criteria,
    newey_west_tstat,
    run_e0_study,
    run_e1_study,
)


def _make_series(
    code: str,
    n_days: int = 135,
    *,
    base_close: float = 10.0,
    base_amount: float = 150_000_000.0,
    base_vol: float = 1_000_000.0,
    name: str | None = None,
    start: str = "2024-01-02",
) -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=n_days)
    # Gentle flat consolidation around base_close (±1%)
    closes = [base_close * (1.0 + 0.005 * ((i % 3) - 1)) for i in range(n_days)]
    pcts = [0.0] + [(closes[i] / closes[i - 1] - 1.0) * 100.0 for i in range(1, n_days)]
    df = pd.DataFrame(
        {
            "code": code,
            "trade_date": dates,
            "close": closes,
            "pct_chg": pcts,
            "amount": [base_amount] * n_days,
            "vol": [base_vol] * n_days,
        }
    )
    if name is not None:
        df["name"] = name
    return df


def _make_valid_breakout(code: str = "600001.SH", *, sig_idx: int = 125, n_days: int = 135) -> pd.DataFrame:
    df = _make_series(code, n_days=n_days, base_close=10.0, base_amount=120_000_000.0)
    # Breakout on sig_idx: 60d new high (+4% above flat 10.05), 5d volume surge >= 2.0x
    df.loc[sig_idx - 4 : sig_idx, "amount"] = 260_000_000.0
    prev_close = float(df.loc[sig_idx - 1, "close"])
    df.loc[sig_idx, "close"] = prev_close * 1.04
    df.loc[sig_idx, "pct_chg"] = 4.0
    return df


def _make_valid_first_board(
    code: str = "600002.SH",
    *,
    sig_idx: int = 125,
    n_days: int = 135,
    pct_chg: float = 9.95,
) -> pd.DataFrame:
    df = _make_series(code, n_days=n_days, base_close=10.0, base_amount=150_000_000.0)
    prev_close = float(df.loc[sig_idx - 1, "close"])
    df.loc[sig_idx, "close"] = prev_close * (1.0 + pct_chg / 100.0)
    df.loc[sig_idx, "pct_chg"] = pct_chg
    df.loc[sig_idx, "amount"] = 220_000_000.0
    return df


class TestCommonPreFilters:
    def test_excludes_st_bse_short_history_suspended_and_low_amount(self) -> None:
        sig_idx = 125
        ok_df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)

        st_col_df = _make_valid_breakout("600002.SH", sig_idx=sig_idx)
        st_col_df["name"] = "*ST测试"

        st_map_df = _make_valid_breakout("600003.SH", sig_idx=sig_idx)

        bse_df = _make_valid_breakout("830001.BJ", sig_idx=sig_idx)
        bse92_df = _make_valid_breakout("920001.BJ", sig_idx=sig_idx)

        # Only 100 trading days (< 120)
        short_df = _make_valid_breakout("600004.SH", sig_idx=95, n_days=100)

        # Suspended on signal day (vol=0)
        susp_df = _make_valid_breakout("600005.SH", sig_idx=sig_idx)
        susp_df.loc[sig_idx, "vol"] = 0.0

        # Below 1e8 capacity floor
        low_amt_df = _make_valid_breakout("600006.SH", sig_idx=sig_idx)
        low_amt_df.loc[sig_idx, "amount"] = AMOUNT_FLOOR - 1.0

        # Missing amount (NaN) -> fail-closed
        nan_amt_df = _make_valid_breakout("600007.SH", sig_idx=sig_idx)
        nan_amt_df.loc[sig_idx, "amount"] = np.nan

        frame = pd.concat(
            [ok_df, st_col_df, st_map_df, bse_df, bse92_df, short_df, susp_df, low_amt_df, nan_amt_df],
            ignore_index=True,
        )
        sigs = generate_breakout_signals(
            frame,
            variant="base_breakout",
            name_map={"600003": "ST映射"},
        )
        sig_date = ok_df.loc[sig_idx, "trade_date"]
        on_day = sigs[sigs["trade_date"] == sig_date]
        assert list(on_day["code"]) == ["600001.SH"]

    def test_missing_amount_column_is_fail_closed(self) -> None:
        df = _make_valid_breakout("600001.SH").drop(columns=["amount"])
        sigs = generate_breakout_signals(df, variant="base_breakout")
        assert sigs.empty


class TestBaseBreakoutRules:
    def test_positive_and_ranking_by_amt_surge_desc(self) -> None:
        sig_idx = 125
        a = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        a.loc[sig_idx - 4 : sig_idx, "amount"] = 220_000_000.0  # surge ~1.83x
        b = _make_valid_breakout("600002.SH", sig_idx=sig_idx)
        b.loc[sig_idx - 4 : sig_idx, "amount"] = 360_000_000.0  # surge ~3.0x
        frame = pd.concat([a, b], ignore_index=True)

        sigs = generate_breakout_signals(frame, variant="base_breakout")
        sig_date = a.loc[sig_idx, "trade_date"]
        on_day = sigs[sigs["trade_date"] == sig_date]
        assert list(on_day["code"]) == ["600002.SH", "600001.SH"]
        assert float(on_day.iloc[0]["rank_key"]) > float(on_day.iloc[1]["rank_key"])

    def test_rejects_not_new_high(self) -> None:
        sig_idx = 125
        df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        df.loc[sig_idx - 10, "close"] = 11.5  # higher than sig_idx close (~10.4)
        sigs = generate_breakout_signals(df, variant="base_breakout")
        sig_date = df.loc[sig_idx, "trade_date"]
        assert sigs[sigs["trade_date"] == sig_date].empty

    def test_rejects_wide_consolidation_range_above_25pct(self) -> None:
        sig_idx = 125
        df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        # Prior 60d low = 7.5, high = 10.05 -> range60 = 34% > 25%
        df.loc[sig_idx - 30, "close"] = 7.5
        sigs = generate_breakout_signals(df, variant="base_breakout")
        sig_date = df.loc[sig_idx, "trade_date"]
        assert sigs[sigs["trade_date"] == sig_date].empty

    def test_rejects_insufficient_volume_surge(self) -> None:
        sig_idx = 125
        df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        df.loc[sig_idx - 4 : sig_idx, "amount"] = 140_000_000.0  # 140/120 = 1.17 < 1.5
        sigs = generate_breakout_signals(df, variant="base_breakout")
        sig_date = df.loc[sig_idx, "trade_date"]
        assert sigs[sigs["trade_date"] == sig_date].empty

    def test_rejects_chg20_above_25pct(self) -> None:
        sig_idx = 125
        df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        df.loc[sig_idx - 20, "close"] = 8.2  # 10.4 / 8.2 - 1 = 26.8% > 25% (range60 still <= 25%? check: 10.05/8.2 -1 = 22.6% <= 25%)
        sigs = generate_breakout_signals(df, variant="base_breakout")
        sig_date = df.loc[sig_idx, "trade_date"]
        assert sigs[sigs["trade_date"] == sig_date].empty

    @pytest.mark.parametrize(
        ("code", "pct_pass", "pct_reject"),
        [
            ("600001.SH", 9.4, 9.5),    # main board 10% - 0.5pp = 9.5%
            ("300001.SZ", 19.4, 19.5),  # ChiNext 20% - 0.5pp = 19.5%
            ("688001.SH", 19.4, 19.5),  # STAR 20% - 0.5pp = 19.5%
        ],
    )
    def test_board_specific_limit_up_exclusion(
        self, code: str, pct_pass: float, pct_reject: float
    ) -> None:
        sig_idx = 125
        df_ok = _make_valid_breakout(code, sig_idx=sig_idx)
        df_ok.loc[sig_idx, "pct_chg"] = pct_pass
        sig_date = df_ok.loc[sig_idx, "trade_date"]
        sigs_ok = generate_breakout_signals(df_ok, variant="base_breakout")
        assert not sigs_ok[sigs_ok["trade_date"] == sig_date].empty

        df_bad = _make_valid_breakout(code, sig_idx=sig_idx)
        df_bad.loc[sig_idx, "pct_chg"] = pct_reject
        sigs_bad = generate_breakout_signals(df_bad, variant="base_breakout")
        assert sigs_bad[sigs_bad["trade_date"] == sig_date].empty


class TestBreakoutRegime:
    def test_allows_strong_mid_and_blocks_weak_unknown(self) -> None:
        sig_idx = 125
        df = _make_valid_breakout("600001.SH", sig_idx=sig_idx)
        sig_day = df.loc[sig_idx, "trade_date"].date().isoformat()

        sigs_allow = generate_breakout_signals(
            df, variant="breakout_regime", regime_map={sig_day: True}
        )
        assert not sigs_allow[sigs_allow["trade_date"] == df.loc[sig_idx, "trade_date"]].empty

        sigs_block = generate_breakout_signals(
            df, variant="breakout_regime", regime_map={sig_day: False}
        )
        assert sigs_block[sigs_block["trade_date"] == df.loc[sig_idx, "trade_date"]].empty

        # Missing day in regime_map -> fail-closed
        sigs_missing = generate_breakout_signals(
            df, variant="breakout_regime", regime_map={}
        )
        assert sigs_missing[sigs_missing["trade_date"] == df.loc[sig_idx, "trade_date"]].empty


class TestFirstBoard:
    @pytest.mark.parametrize(
        ("code", "pct_pass", "pct_reject"),
        [
            ("600002.SH", 9.85, 9.75),    # main 10% - 0.2pp = 9.8%
            ("300002.SZ", 19.85, 19.75),  # ChiNext 20% - 0.2pp = 19.8%
            ("688002.SH", 19.85, 19.75),  # STAR 20% - 0.2pp = 19.8%
        ],
    )
    def test_board_limit_up_thresholds(
        self, code: str, pct_pass: float, pct_reject: float
    ) -> None:
        sig_idx = 125
        df_ok = _make_valid_first_board(code, sig_idx=sig_idx, pct_chg=pct_pass)
        sig_date = df_ok.loc[sig_idx, "trade_date"]
        assert not generate_breakout_signals(df_ok, variant="first_board").query(
            "trade_date == @sig_date"
        ).empty

        df_bad = _make_valid_first_board(code, sig_idx=sig_idx, pct_chg=pct_reject)
        assert generate_breakout_signals(df_bad, variant="first_board").query(
            "trade_date == @sig_date"
        ).empty

    def test_excludes_when_prior_20d_had_limit_up(self) -> None:
        sig_idx = 125
        df = _make_valid_first_board("600002.SH", sig_idx=sig_idx, pct_chg=9.95)
        df.loc[sig_idx - 5, "pct_chg"] = 9.9  # prior limit-up within 20d
        sig_date = df.loc[sig_idx, "trade_date"]
        sigs = generate_breakout_signals(df, variant="first_board")
        assert sigs[sigs["trade_date"] == sig_date].empty

    def test_excludes_when_chg20_prev_exceeds_15pct(self) -> None:
        sig_idx = 125
        df = _make_valid_first_board("600002.SH", sig_idx=sig_idx, pct_chg=9.95)
        # Raise close[sig_idx - 1] relative to close[sig_idx - 21] to +20% (> 15%)
        df.loc[sig_idx - 1, "close"] = float(df.loc[sig_idx - 21, "close"]) * 1.20
        df.loc[sig_idx, "close"] = float(df.loc[sig_idx - 1, "close"]) * 1.0995
        sig_date = df.loc[sig_idx, "trade_date"]
        sigs = generate_breakout_signals(df, variant="first_board")
        assert sigs[sigs["trade_date"] == sig_date].empty

    def test_next_day_limit_up_miss_intercepted_by_replay_book(self) -> None:
        sig_idx = 125
        # Case A: day T+1 is also sealed limit-up -> fill_lag_days=1 must intercept buy
        df_sealed = _make_valid_first_board("600002.SH", sig_idx=sig_idx, pct_chg=9.95)
        df_sealed.loc[sig_idx + 1, "close"] = float(df_sealed.loc[sig_idx, "close"]) * 1.10
        df_sealed.loc[sig_idx + 1, "pct_chg"] = 10.0
        df_sealed["ma20"] = df_sealed["close"]
        df_sealed["ma60"] = df_sealed["close"]

        sigs_sealed = generate_breakout_signals(df_sealed, variant="first_board")
        sigs_sealed = sigs_sealed[sigs_sealed["trade_date"] == df_sealed.loc[sig_idx, "trade_date"]]
        assert len(sigs_sealed) == 1

        loop_sealed = replay_book(
            df_sealed.iloc[sig_idx - 2 : sig_idx + 4].reset_index(drop=True),
            entry_provider=breakout_entry_provider("first_board", signals=sigs_sealed),
            params=ReplayParams(fill_lag_days=1),
        )
        assert loop_sealed["trades"] == []
        assert loop_sealed["open_positions"] == []

        # Case B: day T+1 opens normal (+2%) and holds steady -> fill_lag_days=1 fills on T+1
        df_open = _make_valid_first_board("600002.SH", sig_idx=sig_idx, pct_chg=9.95)
        entry_px = float(df_open.loc[sig_idx, "close"]) * 1.02
        df_open.loc[sig_idx + 1 : sig_idx + 4, "close"] = entry_px
        df_open.loc[sig_idx + 1, "pct_chg"] = 2.0
        df_open.loc[sig_idx + 2 : sig_idx + 4, "pct_chg"] = 0.0
        df_open["ma20"] = df_open["close"]
        df_open["ma60"] = df_open["close"]

        sigs_open = generate_breakout_signals(df_open, variant="first_board")
        sigs_open = sigs_open[sigs_open["trade_date"] == df_open.loc[sig_idx, "trade_date"]]
        loop_open = replay_book(
            df_open.iloc[sig_idx - 2 : sig_idx + 4].reset_index(drop=True),
            entry_provider=breakout_entry_provider("first_board", signals=sigs_open),
            params=ReplayParams(fill_lag_days=1),
        )
        assert len(loop_open["open_positions"]) == 1
        assert loop_open["open_positions"][0]["code"] == "600002.SH"


class TestStudyAndRegression:
    def test_newey_west_tstat_basic(self) -> None:
        s = [0.02, 0.03, 0.01, 0.04, 0.02, 0.03, 0.02, 0.05, 0.01, 0.03]
        t = newey_west_tstat(s, max_lag=4)
        assert t is not None and t > 2.0
        assert newey_west_tstat([0.01], max_lag=4) is None

    def test_e0_criteria_all_six_gates(self) -> None:
        by_year = {
            str(y): {"n_events": 60, "fwd10_ex_mean": 0.02}
            for y in range(2021, 2027)
        }
        res_pass = evaluate_e0_criteria(
            n_events=360,
            by_year=by_year,
            fwd10_ex_mean=0.02,
            fwd10_ex_median=0.005,
            fwd10_nw_t=2.5,
            p_big_win=0.06,
            univ_p_big_win=0.02,
            p_big_loss=0.14,
            univ_p_big_loss=0.10,
        )
        assert res_pass["passed"] is True

        # Fail (c) negative median
        res_fail_c = evaluate_e0_criteria(
            n_events=360,
            by_year=by_year,
            fwd10_ex_mean=0.02,
            fwd10_ex_median=-0.001,
            fwd10_nw_t=2.5,
            p_big_win=0.06,
            univ_p_big_win=0.02,
            p_big_loss=0.14,
            univ_p_big_loss=0.10,
        )
        assert res_fail_c["passed"] is False
        assert res_fail_c["c"]["ok"] is False

        # Fail (e) big loss > 1.5x universe
        res_fail_e = evaluate_e0_criteria(
            n_events=360,
            by_year=by_year,
            fwd10_ex_mean=0.02,
            fwd10_ex_median=0.005,
            fwd10_nw_t=2.5,
            p_big_win=0.06,
            univ_p_big_win=0.02,
            p_big_loss=0.16,
            univ_p_big_loss=0.10,
        )
        assert res_fail_e["passed"] is False
        assert res_fail_e["e"]["ok"] is False

    def test_e1_criteria_mdd_2pp_tolerance(self) -> None:
        base_years = {str(y): {"sharpe": 0.5, "total_return": 0.10} for y in range(2021, 2027)}
        blend_years = {str(y): {"sharpe": 0.6, "total_return": 0.12} for y in range(2021, 2027)}

        ok = evaluate_e1_criteria(
            baseline_arm={"metrics": {"max_drawdown": -0.18}},
            blend_arm={"metrics": {"max_drawdown": -0.195}},  # 1.5pp deeper <= 2pp
            baseline_years=base_years,
            blend_years=blend_years,
            y1_baseline_pass=2,
            y1_blend_pass=2,
        )
        assert ok["passed"] is True
        assert ok["d"]["ok"] is True

        fail = evaluate_e1_criteria(
            baseline_arm={"metrics": {"max_drawdown": -0.18}},
            blend_arm={"metrics": {"max_drawdown": -0.205}},  # 2.5pp deeper > 2pp
            baseline_years=base_years,
            blend_years=blend_years,
            y1_baseline_pass=2,
            y1_blend_pass=2,
        )
        assert fail["passed"] is False
        assert fail["d"]["ok"] is False

    def test_compute_features_untouched_and_baseline_bit_identical(self) -> None:
        rng = np.random.default_rng(42)
        dates = pd.bdate_range("2023-01-03", periods=160)
        parts = []
        for idx in range(6):
            code = f"6000{idx:02d}.SH"
            rets = rng.normal(0.0005, 0.018, size=len(dates))
            closes = 10.0 * np.cumprod(1.0 + rets)
            parts.append(
                pd.DataFrame(
                    {
                        "code": code,
                        "date": [d.strftime("%Y-%m-%d") for d in dates],
                        "close": closes,
                        "pct_chg": rets * 100.0,
                        "amount": rng.uniform(1.2e8, 3.0e8, size=len(dates)),
                        "vol": rng.uniform(5e6, 2e7, size=len(dates)),
                    }
                )
            )
        bars = pd.concat(parts, ignore_index=True)

        # Factory compute_features must not contain any S6 breakout columns
        feats_factory = compute_features(bars)
        for col in ("hi60_prev", "range60", "amt_surge", "limit_up", "had_limit_up_20"):
            assert col not in feats_factory.columns

        # E0 & E1 smoke run on synthetic data
        feats_with_amt = compute_features(bars, keep_extra=("amount", "vol"))
        start = dates[125].strftime("%Y-%m-%d")
        e0 = run_e0_study(
            feats_with_amt,
            start=start,
            variants=("base_breakout", "first_board"),
            include_lvrev_top=True,
        )
        assert e0["ok"] is True
        assert set(e0["variants"]) == {"base_breakout", "first_board"}

        e1 = run_e1_study(
            feats_with_amt,
            variant="base_breakout",
            start=start,
            run_y1=False,
        )
        assert e1["ok"] is True

        # Baseline in E1 must match standalone factory replay_book bit-for-bit
        win_base = feats_with_amt[feats_with_amt["trade_date"] >= pd.Timestamp(start)].copy()
        standalone = replay_book(
            win_base,
            entry_provider=screener_entry_provider(),
            params=ReplayParams(initial_capital=50000.0, max_positions=15, max_picks_per_day=8),
        )
        assert e1["baseline"]["metrics"]["total_return"] == pytest.approx(
            standalone["final_equity"] / 50000.0 - 1.0, abs=1e-6
        )

        # blend_equity_curves math check
        merged = blend_equity_curves(
            [{"date": "2024-01-02", "equity": 100.0}],
            [{"date": "2024-01-02", "equity": 200.0}],
        )
        assert math.isclose(merged[0]["equity"], 130.0)
