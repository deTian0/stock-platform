"""S6 momentum / breakout school offline study (E0 event study + E1 book_replay).

Plan: ``docs/plans/momentum-breakout-school.md``.
CLI: ``stock-platform-breakout-study --stage e0|e1 [--variant ...]``.
Read-only ``market.db``; outputs to ``local/breakout_study/`` (never committed).
Factory lvrev / ``book_replay`` / ``ExitPolicy`` are untouched. SIMULATE only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from .book_replay import ReplayParams, replay_book, screener_entry_provider
from .breakout_signals import (
    VARIANTS,
    breakout_entry_provider,
    compute_breakout_features,
    generate_breakout_signals,
)
from .dotenv import load_dotenv
from .lvrev import score_lvrev
from .lvrev_enhancement import (
    BASELINE,
    build_lvrev_regime_map,
    year_slice_metrics,
)
from .portfolio import compute_metrics
from .rules import ExitPolicy
from .strategy_ab import _review_block

PLAN_DOC = "docs/plans/momentum-breakout-school.md"

#: Frozen E0 thresholds (plan §3 E0).
E0_MIN_EVENTS_TOTAL: int = 300
E0_MIN_EVENTS_PER_YEAR: int = 20
E0_MIN_NW_T: float = 2.0
E0_BIG_WIN_THRESHOLD: float = 0.30
E0_BIG_LOSS_THRESHOLD: float = -0.10
E0_BIG_WIN_MULT: float = 2.0
E0_BIG_LOSS_MAX_MULT: float = 1.5
E0_MIN_POSITIVE_YEARS: int = 4

#: Frozen E1 blend weights and MDD tolerance (plan §3 E1).
BLEND_LVREV_WEIGHT: float = 0.70
BLEND_S6_WEIGHT: float = 0.30
E1_MAX_MDD_WORSE_PP: float = 0.02  # 2 percentage points


def newey_west_tstat(series: Sequence[float] | pd.Series, *, max_lag: int) -> float | None:
    """Newey-West HAC t-statistic for the mean of a time-ordered series.

    Uses Bartlett kernel weights ``1 - k / (max_lag + 1)`` for lags ``1..max_lag``.
    Returns ``None`` when fewer than 2 finite observations or zero variance.
    """
    arr = np.asarray(series, dtype="float64")
    arr = arr[np.isfinite(arr)]
    n = int(arr.size)
    if n < 2:
        return None
    mean = float(arr.mean())
    e = arr - mean
    gamma0 = float(np.dot(e, e) / n)
    lag = max(0, min(int(max_lag), n - 1))
    lrv = gamma0
    for k in range(1, lag + 1):
        w = 1.0 - k / (lag + 1.0)
        gk = float(np.dot(e[k:], e[:-k]) / n)
        lrv += 2.0 * w * gk
    if lrv <= 0.0 or not math.isfinite(lrv):
        return None
    se = math.sqrt(lrv / n)
    if se <= 0.0:
        return None
    return float(mean / se)


def attach_forward_returns(df: pd.DataFrame) -> pd.DataFrame:
    """Attach per-code ``fwd5`` / ``fwd10`` from dividend-adjusted ``close``.

    Also attaches ``next_limit_up`` (whether the code's next trading bar is
    limit-up under ``limit_up``) for ``first_board`` miss-rate diagnostics.
    """
    out = df.sort_values(["code", "trade_date"], kind="mergesort").reset_index(drop=True)
    close = pd.to_numeric(out["close"], errors="coerce").astype("float64")
    g_close = close.groupby(out["code"], sort=False)
    c5 = g_close.shift(-5)
    c10 = g_close.shift(-10)
    out["fwd5"] = np.where((close > 0.0) & c5.notna(), c5 / close - 1.0, np.nan)
    out["fwd10"] = np.where((close > 0.0) & c10.notna(), c10 / close - 1.0, np.nan)
    if "limit_up" in out.columns:
        out["next_limit_up"] = (
            out["limit_up"].astype("float64").groupby(out["code"], sort=False).shift(-1)
        )
    return out


def _compute_lvrev_top_signals(
    df: pd.DataFrame,
    *,
    min_pick_score: float = 0.80,
) -> pd.DataFrame:
    """lvrev top signals (composite_score >= 0.80) on the tradable universe for E0 comparison."""
    need = {"code", "trade_date", "vol20", "rev_chg"}
    if not need.issubset(df.columns):
        return pd.DataFrame(columns=["code", "trade_date", "variant", "rank_key"])

    trad = df[df["is_tradable"].astype(bool)]
    if trad.empty:
        return pd.DataFrame(columns=["code", "trade_date", "variant", "rank_key"])

    parts: list[pd.DataFrame] = []
    for day, grp in trad.groupby("trade_date", sort=True):
        scored = score_lvrev(grp)
        top = scored[scored["composite_score"] >= min_pick_score]
        if top.empty:
            continue
        part = pd.DataFrame(
            {
                "code": top["code"].astype(str).values,
                "trade_date": day,
                "variant": "lvrev_top",
                "rank_key": top["composite_score"].astype("float64").values,
            }
        )
        parts.append(part)
    if not parts:
        return pd.DataFrame(columns=["code", "trade_date", "variant", "rank_key"])
    return pd.concat(parts, ignore_index=True)


def evaluate_e0_criteria(
    *,
    n_events: int,
    by_year: Mapping[str, Mapping[str, Any]],
    fwd10_ex_mean: float | None,
    fwd10_ex_median: float | None,
    fwd10_nw_t: float | None,
    p_big_win: float | None,
    univ_p_big_win: float | None,
    p_big_loss: float | None,
    univ_p_big_loss: float | None,
) -> dict[str, Any]:
    """Apply the six pre-registered E0 pass criteria (plan §3 E0). Any fail ⇒ fail."""
    year_keys = sorted(by_year.keys(), key=int)
    min_year_events = min((int(by_year[y].get("n_events", 0)) for y in year_keys), default=0)
    a_ok = (n_events >= E0_MIN_EVENTS_TOTAL) and (len(year_keys) > 0) and (min_year_events >= E0_MIN_EVENTS_PER_YEAR)

    b_ok = (
        fwd10_ex_mean is not None
        and fwd10_nw_t is not None
        and float(fwd10_ex_mean) > 0.0
        and float(fwd10_nw_t) >= E0_MIN_NW_T
    )
    c_ok = fwd10_ex_median is not None and float(fwd10_ex_median) >= 0.0
    d_ok = (
        p_big_win is not None
        and univ_p_big_win is not None
        and float(univ_p_big_win) > 0.0
        and float(p_big_win) >= E0_BIG_WIN_MULT * float(univ_p_big_win)
    )
    e_ok = (
        p_big_loss is not None
        and univ_p_big_loss is not None
        and float(p_big_loss) <= E0_BIG_LOSS_MAX_MULT * float(univ_p_big_loss)
    )
    pos_years = sum(
        1
        for y in year_keys
        if by_year[y].get("fwd10_ex_mean") is not None
        and float(by_year[y]["fwd10_ex_mean"]) > 0.0
    )
    f_ok = pos_years >= E0_MIN_POSITIVE_YEARS

    passed = bool(a_ok and b_ok and c_ok and d_ok and e_ok and f_ok)
    return {
        "passed": passed,
        "a": {
            "ok": a_ok,
            "n_events": n_events,
            "min_year_events": min_year_events,
            "needed_total": E0_MIN_EVENTS_TOTAL,
            "needed_per_year": E0_MIN_EVENTS_PER_YEAR,
        },
        "b": {
            "ok": b_ok,
            "fwd10_ex_mean": fwd10_ex_mean,
            "nw_t": fwd10_nw_t,
            "needed_nw_t": E0_MIN_NW_T,
        },
        "c": {
            "ok": c_ok,
            "fwd10_ex_median": fwd10_ex_median,
        },
        "d": {
            "ok": d_ok,
            "p_big_win": p_big_win,
            "univ_p_big_win": univ_p_big_win,
            "ratio": (
                float(p_big_win) / float(univ_p_big_win)
                if p_big_win is not None and univ_p_big_win and float(univ_p_big_win) > 0
                else None
            ),
            "needed_mult": E0_BIG_WIN_MULT,
        },
        "e": {
            "ok": e_ok,
            "p_big_loss": p_big_loss,
            "univ_p_big_loss": univ_p_big_loss,
            "ratio": (
                float(p_big_loss) / float(univ_p_big_loss)
                if p_big_loss is not None and univ_p_big_loss and float(univ_p_big_loss) > 0
                else None
            ),
            "max_mult": E0_BIG_LOSS_MAX_MULT,
        },
        "f": {
            "ok": f_ok,
            "positive_years": pos_years,
            "total_years": len(year_keys),
            "needed": E0_MIN_POSITIVE_YEARS,
        },
    }


def _summarize_signal_events(
    signals: pd.DataFrame,
    *,
    window_df: pd.DataFrame,
    daily_univ: pd.DataFrame,
    all_years: Sequence[int],
    total_big_winners: int,
) -> dict[str, Any]:
    """Compute E0 event-study stats for one signal table against same-day universe."""
    if signals is None or signals.empty:
        by_year = {
            str(y): {
                "n_events": 0,
                "n_valid_fwd10": 0,
                "fwd5_ex_mean": None,
                "fwd10_ex_mean": None,
                "fwd10_ex_median": None,
            }
            for y in all_years
        }
        crit = evaluate_e0_criteria(
            n_events=0,
            by_year=by_year,
            fwd10_ex_mean=None,
            fwd10_ex_median=None,
            fwd10_nw_t=None,
            p_big_win=None,
            univ_p_big_win=None,
            p_big_loss=None,
            univ_p_big_loss=None,
        )
        return {
            "n_events": 0,
            "n_valid_fwd5": 0,
            "n_valid_fwd10": 0,
            "n_signal_days": 0,
            "fwd5_mean": None,
            "fwd5_ex_mean": None,
            "fwd5_ex_median": None,
            "fwd5_nw_t": None,
            "fwd10_mean": None,
            "fwd10_ex_mean": None,
            "fwd10_ex_median": None,
            "fwd10_nw_t": None,
            "p_big_win": None,
            "same_day_univ_p_big_win": None,
            "p_big_loss": None,
            "same_day_univ_p_big_loss": None,
            "big_win_hits": 0,
            "big_win_coverage": 0.0 if total_big_winners > 0 else None,
            "next_day_limit_up_miss_rate": None,
            "by_year": by_year,
            "criteria": crit,
        }

    merge_cols = ["code", "trade_date", "fwd5", "fwd10"]
    if "next_limit_up" in window_df.columns:
        merge_cols.append("next_limit_up")

    ev = signals[["code", "trade_date", "rank_key"]].merge(
        window_df[merge_cols],
        on=["code", "trade_date"],
        how="inner",
    )
    ev = ev.merge(daily_univ, on="trade_date", how="inner")
    ev["year"] = pd.to_datetime(ev["trade_date"]).dt.year
    ev["ex_fwd5"] = ev["fwd5"] - ev["univ_fwd5_mean"]
    ev["ex_fwd10"] = ev["fwd10"] - ev["univ_fwd10_mean"]

    n_events = int(len(ev))
    v5 = ev[ev["ex_fwd5"].notna()]
    v10 = ev[ev["ex_fwd10"].notna()]

    fwd5_mean = float(v5["fwd5"].mean()) if not v5.empty else None
    fwd5_ex_mean = float(v5["ex_fwd5"].mean()) if not v5.empty else None
    fwd5_ex_median = float(v5["ex_fwd5"].median()) if not v5.empty else None
    daily_ex5 = v5.groupby("trade_date", sort=True)["ex_fwd5"].mean()
    fwd5_nw_t = newey_west_tstat(daily_ex5, max_lag=4)

    fwd10_mean = float(v10["fwd10"].mean()) if not v10.empty else None
    fwd10_ex_mean = float(v10["ex_fwd10"].mean()) if not v10.empty else None
    fwd10_ex_median = float(v10["ex_fwd10"].median()) if not v10.empty else None
    daily_ex10 = v10.groupby("trade_date", sort=True)["ex_fwd10"].mean()
    fwd10_nw_t = newey_west_tstat(daily_ex10, max_lag=9)

    p_big_win = float((v10["fwd10"] >= E0_BIG_WIN_THRESHOLD).mean()) if not v10.empty else None
    p_big_loss = float((v10["fwd10"] <= E0_BIG_LOSS_THRESHOLD).mean()) if not v10.empty else None
    same_day_univ_win = float(v10["univ_p_big_win"].mean()) if not v10.empty else None
    same_day_univ_loss = float(v10["univ_p_big_loss"].mean()) if not v10.empty else None

    big_win_hits = int((v10["fwd10"] >= E0_BIG_WIN_THRESHOLD).sum()) if not v10.empty else 0
    big_win_cov = (big_win_hits / total_big_winners) if total_big_winners > 0 else None

    miss_rate: float | None = None
    if "next_limit_up" in ev.columns:
        valid_next = ev["next_limit_up"].dropna()
        if not valid_next.empty:
            miss_rate = float((valid_next > 0.0).mean())

    by_year: dict[str, dict[str, Any]] = {}
    for y in all_years:
        sub = ev[ev["year"] == y]
        sub5 = sub[sub["ex_fwd5"].notna()]
        sub10 = sub[sub["ex_fwd10"].notna()]
        by_year[str(y)] = {
            "n_events": int(len(sub)),
            "n_valid_fwd10": int(len(sub10)),
            "fwd5_ex_mean": float(sub5["ex_fwd5"].mean()) if not sub5.empty else None,
            "fwd10_ex_mean": float(sub10["ex_fwd10"].mean()) if not sub10.empty else None,
            "fwd10_ex_median": float(sub10["ex_fwd10"].median()) if not sub10.empty else None,
        }

    crit = evaluate_e0_criteria(
        n_events=n_events,
        by_year=by_year,
        fwd10_ex_mean=fwd10_ex_mean,
        fwd10_ex_median=fwd10_ex_median,
        fwd10_nw_t=fwd10_nw_t,
        p_big_win=p_big_win,
        univ_p_big_win=same_day_univ_win,
        p_big_loss=p_big_loss,
        univ_p_big_loss=same_day_univ_loss,
    )

    return {
        "n_events": n_events,
        "n_valid_fwd5": int(len(v5)),
        "n_valid_fwd10": int(len(v10)),
        "n_signal_days": int(ev["trade_date"].nunique()),
        "fwd5_mean": fwd5_mean,
        "fwd5_ex_mean": fwd5_ex_mean,
        "fwd5_ex_median": fwd5_ex_median,
        "fwd5_nw_t": fwd5_nw_t,
        "fwd10_mean": fwd10_mean,
        "fwd10_ex_mean": fwd10_ex_mean,
        "fwd10_ex_median": fwd10_ex_median,
        "fwd10_nw_t": fwd10_nw_t,
        "p_big_win": p_big_win,
        "same_day_univ_p_big_win": same_day_univ_win,
        "p_big_loss": p_big_loss,
        "same_day_univ_p_big_loss": same_day_univ_loss,
        "big_win_hits": big_win_hits,
        "big_win_coverage": big_win_cov,
        "next_day_limit_up_miss_rate": miss_rate,
        "by_year": by_year,
        "criteria": crit,
    }


def run_e0_study(
    feats_full: pd.DataFrame,
    *,
    start: str = "2021-01-04",
    end: str | None = None,
    variants: Sequence[str] = VARIANTS,
    name_map: Mapping[str, str] | None = None,
    regime_map: Mapping[str, bool] | None = None,
    min_listed_days: int = 120,
    include_lvrev_top: bool = True,
) -> dict[str, Any]:
    """Run E0 event study over ``[start, end]`` using full warmup history."""
    if feats_full is None or feats_full.empty:
        return {"ok": False, "stage": "e0", "reason": "empty_frame"}

    bf = compute_breakout_features(
        feats_full,
        name_map=name_map,
        min_listed_days=min_listed_days,
    )
    bf = attach_forward_returns(bf)

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else pd.Timestamp(bf["trade_date"].max())
    window_df = bf[(bf["trade_date"] >= start_ts) & (bf["trade_date"] <= end_ts)].copy()
    if window_df.empty:
        return {"ok": False, "stage": "e0", "reason": "empty_window"}

    trad = window_df[window_df["is_tradable"].astype(bool)]
    trad10 = trad[trad["fwd10"].notna()]
    trad5 = trad[trad["fwd5"].notna()]

    daily5 = trad5.groupby("trade_date", sort=True)["fwd5"].mean().rename("univ_fwd5_mean")
    daily10 = trad10.groupby("trade_date", sort=True).agg(
        univ_fwd10_mean=("fwd10", "mean"),
        univ_p_big_win=("fwd10", lambda s: float((s >= E0_BIG_WIN_THRESHOLD).mean())),
        univ_p_big_loss=("fwd10", lambda s: float((s <= E0_BIG_LOSS_THRESHOLD).mean())),
    )
    daily_univ = daily10.join(daily5, how="outer").reset_index()

    all_years = sorted(pd.to_datetime(window_df["trade_date"]).dt.year.unique().tolist())
    total_big_winners = int((trad10["fwd10"] >= E0_BIG_WIN_THRESHOLD).sum())
    univ_summary = {
        "n_tradable_rows": int(len(trad)),
        "n_valid_fwd10": int(len(trad10)),
        "n_days": int(trad["trade_date"].nunique()),
        "fwd5_mean": float(trad5["fwd5"].mean()) if not trad5.empty else None,
        "fwd10_mean": float(trad10["fwd10"].mean()) if not trad10.empty else None,
        "fwd10_median": float(trad10["fwd10"].median()) if not trad10.empty else None,
        "p_big_win": float((trad10["fwd10"] >= E0_BIG_WIN_THRESHOLD).mean()) if not trad10.empty else None,
        "p_big_loss": float((trad10["fwd10"] <= E0_BIG_LOSS_THRESHOLD).mean()) if not trad10.empty else None,
        "total_big_winners": total_big_winners,
    }

    if regime_map is None and "breakout_regime" in variants:
        regime_map = build_lvrev_regime_map(window_df, name_map=name_map)

    results: dict[str, dict[str, Any]] = {}
    passed_variants: list[str] = []
    for vid in variants:
        sigs = generate_breakout_signals(
            window_df,
            variant=vid,
            name_map=name_map,
            regime_map=regime_map,
            min_listed_days=min_listed_days,
            precomputed=True,
        )
        summary = _summarize_signal_events(
            sigs,
            window_df=window_df,
            daily_univ=daily_univ,
            all_years=all_years,
            total_big_winners=total_big_winners,
        )
        results[vid] = summary
        if summary["criteria"]["passed"]:
            passed_variants.append(vid)

    lvrev_ref: dict[str, Any] | None = None
    if include_lvrev_top:
        lvrev_sigs = _compute_lvrev_top_signals(window_df)
        lvrev_ref = _summarize_signal_events(
            lvrev_sigs,
            window_df=window_df,
            daily_univ=daily_univ,
            all_years=all_years,
            total_big_winners=total_big_winners,
        )

    return {
        "ok": True,
        "stage": "e0",
        "plan": PLAN_DOC,
        "start": start_ts.date().isoformat(),
        "end": end_ts.date().isoformat(),
        "universe": univ_summary,
        "variants": results,
        "lvrev_top": lvrev_ref,
        "passed_variants": passed_variants,
        "environment": "SIMULATE",
        "liveTradingEnabled": False,
        "disclaimer": "Research only; not investment advice.",
    }


def blend_equity_curves(
    curve_a: Sequence[Mapping[str, Any]],
    curve_b: Sequence[Mapping[str, Any]],
    *,
    weight_a: float = BLEND_LVREV_WEIGHT,
    weight_b: float = BLEND_S6_WEIGHT,
) -> list[dict[str, Any]]:
    """Merge two independently replayed equity curves by fixed capital weights."""
    map_a = {str(pt["date"]): float(pt["equity"]) for pt in curve_a}
    map_b = {str(pt["date"]): float(pt["equity"]) for pt in curve_b}
    dates = sorted(set(map_a) & set(map_b))
    out: list[dict[str, Any]] = []
    for d in dates:
        eq = weight_a * map_a[d] + weight_b * map_b[d]
        out.append({"date": d, "equity": round(eq, 2)})
    return out


def evaluate_e1_criteria(
    *,
    baseline_arm: Mapping[str, Any],
    blend_arm: Mapping[str, Any],
    baseline_years: Mapping[str, Mapping[str, Any]],
    blend_years: Mapping[str, Mapping[str, Any]],
    y1_baseline_pass: int,
    y1_blend_pass: int,
    y1_detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply the four pre-registered E1 pass criteria (plan §3 E1).

    Same as ``lvrev_enhancement.evaluate_criteria`` except criterion (d) allows
    at most 2pp deeper max drawdown than baseline.
    """
    years = sorted(set(baseline_years) & set(blend_years), key=int)
    sharpe_wins = 0
    excesses: list[float] = []
    year_rows: list[dict[str, Any]] = []
    for y in years:
        b = baseline_years[y]
        v = blend_years[y]
        b_s, v_s = b.get("sharpe"), v.get("sharpe")
        b_ret, v_ret = b.get("total_return"), v.get("total_return")
        ge = b_s is not None and v_s is not None and float(v_s) >= float(b_s)
        if ge:
            sharpe_wins += 1
        ex = (
            float(v_ret) - float(b_ret)
            if b_ret is not None and v_ret is not None
            else 0.0
        )
        excesses.append(ex)
        year_rows.append(
            {
                "year": int(y),
                "baseline_sharpe": b_s,
                "blend_sharpe": v_s,
                "sharpe_ge_baseline": ge,
                "baseline_return": b_ret,
                "blend_return": v_ret,
                "excess_return": ex,
            }
        )

    a_ok = sharpe_wins >= 4
    total_ex = sum(excesses)
    max_contrib = None
    max_contrib_year = None
    if total_ex <= 0:
        b_ok = False
        b_reason = "六年超额之和 ≤ 0"
    else:
        contribs = [e / total_ex for e in excesses]
        max_i = max(range(len(contribs)), key=lambda i: contribs[i])
        max_contrib = contribs[max_i]
        max_contrib_year = int(years[max_i])
        b_ok = max_contrib <= 0.60
        b_reason = None if b_ok else f"{max_contrib_year} 单年贡献 {max_contrib:.1%} > 60%"

    c_ok = int(y1_blend_pass) >= int(y1_baseline_pass)
    b_mdd = (baseline_arm.get("metrics") or {}).get("max_drawdown")
    v_mdd = (blend_arm.get("metrics") or {}).get("max_drawdown")
    d_ok = (
        b_mdd is not None
        and v_mdd is not None
        and float(v_mdd) >= float(b_mdd) - E1_MAX_MDD_WORSE_PP
    )

    passed = bool(a_ok and b_ok and c_ok and d_ok)
    return {
        "passed": passed,
        "a": {"ok": a_ok, "sharpe_wins": sharpe_wins, "needed": 4, "years": len(years)},
        "b": {
            "ok": b_ok,
            "total_excess": total_ex,
            "max_contribution": max_contrib,
            "max_contribution_year": max_contrib_year,
            "reason": b_reason,
        },
        "c": {
            "ok": c_ok,
            "baseline_pass_windows": int(y1_baseline_pass),
            "blend_pass_windows": int(y1_blend_pass),
            "detail": y1_detail,
        },
        "d": {
            "ok": d_ok,
            "baseline_max_drawdown": b_mdd,
            "blend_max_drawdown": v_mdd,
            "max_worse_pp": E1_MAX_MDD_WORSE_PP,
        },
        "years": year_rows,
    }


def _s6_trade_diagnostics(
    loop: Mapping[str, Any],
    *,
    window_df: pd.DataFrame,
    signals: pd.DataFrame,
) -> dict[str, Any]:
    trades = list(loop.get("trades") or [])
    n_days = int(loop.get("n_days") or 0)
    avg_held = (
        float(np.mean([float(t.get("held_days", 0)) for t in trades]))
        if trades
        else None
    )
    turnover_per_year = (
        round(len(trades) / (n_days / 252.0), 2) if n_days > 0 else 0.0
    )

    # Average entry notional / day's amount (capacity ratio).
    cap_ratios: list[float] = []
    if trades and "amount" in window_df.columns:
        dates = sorted(window_df["trade_date"].unique())
        amt_map = {
            (str(c), pd.Timestamp(d).date().isoformat()): float(a)
            for c, d, a in zip(window_df["code"], window_df["trade_date"], window_df["amount"])
            if pd.notna(a) and float(a) > 0
        }
        for t in trades:
            ei = int(t.get("entry_idx", -1))
            if 0 <= ei < len(dates):
                day_str = pd.Timestamp(dates[ei]).date().isoformat()
                amt = amt_map.get((str(t.get("code")), day_str))
                ev = float(t.get("entry_value") or 0.0)
                if amt and amt > 0 and ev > 0:
                    cap_ratios.append(ev / amt)
    avg_cap_ratio = float(np.mean(cap_ratios)) if cap_ratios else None

    miss_rate: float | None = None
    if not signals.empty and "next_limit_up" in window_df.columns:
        merged = signals[["code", "trade_date"]].merge(
            window_df[["code", "trade_date", "next_limit_up"]],
            on=["code", "trade_date"],
            how="inner",
        )
        valid = merged["next_limit_up"].dropna()
        if not valid.empty:
            miss_rate = float((valid > 0.0).mean())

    return {
        "n_trades": len(trades),
        "avg_held_days": avg_held,
        "turnover_per_year": turnover_per_year,
        "avg_capacity_ratio": avg_cap_ratio,
        "next_day_limit_up_miss_rate": miss_rate,
    }


def run_e1_study(
    feats_full: pd.DataFrame,
    *,
    variant: str,
    start: str = "2021-01-04",
    end: str | None = None,
    params: ReplayParams | None = None,
    name_map: Mapping[str, str] | None = None,
    regime_map: Mapping[str, bool] | None = None,
    min_listed_days: int = 120,
    run_y1: bool = True,
) -> dict[str, Any]:
    """Run E1 portfolio backtest (baseline vs s6_only vs blend_70_30 + trail_tp ref)."""
    from .adoption_gate import (
        AdoptionRule,
        build_windows,
        decide_adoption,
        slice_window,
    )
    from .lvrev_enhancement import _pass_windows

    v = str(variant or "").strip().lower()
    if v not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")

    base_params = params or ReplayParams(
        initial_capital=50000.0,
        max_positions=15,
        max_picks_per_day=8,
        exit_policy=ExitPolicy(),
    )

    bf = compute_breakout_features(
        feats_full,
        name_map=name_map,
        min_listed_days=min_listed_days,
    )
    bf = attach_forward_returns(bf)

    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else pd.Timestamp(bf["trade_date"].max())
    window_df = bf[(bf["trade_date"] >= start_ts) & (bf["trade_date"] <= end_ts)].copy()
    if window_df.empty:
        return {"ok": False, "stage": "e1", "variant": v, "reason": "empty_window"}

    # Preserve exact lvrev frame columns for baseline bit-for-bit parity.
    base_frame = feats_full[
        (pd.to_datetime(feats_full["trade_date"]) >= start_ts)
        & (pd.to_datetime(feats_full["trade_date"]) <= end_ts)
    ].copy()

    if regime_map is None and v == "breakout_regime":
        regime_map = build_lvrev_regime_map(window_df, name_map=name_map)

    sigs = generate_breakout_signals(
        window_df,
        variant=v,
        name_map=name_map,
        regime_map=regime_map,
        min_listed_days=min_listed_days,
        precomputed=True,
    )

    base_loop = replay_book(base_frame, entry_provider=screener_entry_provider(), params=base_params)
    s6_provider = breakout_entry_provider(v, signals=sigs)
    s6_loop = replay_book(window_df, entry_provider=s6_provider, params=base_params)

    blend_curve = blend_equity_curves(base_loop["equity_curve"], s6_loop["equity_curve"])
    initial = float(base_params.initial_capital)

    base_arm = {
        "equity_curve": base_loop["equity_curve"],
        "trades": base_loop["trades"],
        "metrics": compute_metrics(base_loop["equity_curve"], base_loop["trades"], initial_capital=initial),
        "review": _review_block(base_loop["trades"], base_loop.get("open_positions")),
    }
    s6_arm = {
        "equity_curve": s6_loop["equity_curve"],
        "trades": s6_loop["trades"],
        "metrics": compute_metrics(s6_loop["equity_curve"], s6_loop["trades"], initial_capital=initial),
        "review": _review_block(s6_loop["trades"], s6_loop.get("open_positions")),
        "diagnostics": _s6_trade_diagnostics(s6_loop, window_df=window_df, signals=sigs),
    }
    blend_arm = {
        "equity_curve": blend_curve,
        "trades": [],
        "metrics": compute_metrics(blend_curve, [], initial_capital=initial),
    }

    # Reference arm: trail_tp=True (not part of pass/fail verdict per plan §3 E1).
    trail_params = replace(base_params, exit_policy=ExitPolicy(trail_tp=True))
    s6_trail_loop = replay_book(window_df, entry_provider=s6_provider, params=trail_params)
    blend_trail_curve = blend_equity_curves(base_loop["equity_curve"], s6_trail_loop["equity_curve"])
    trail_ref = {
        "s6_only": compute_metrics(
            s6_trail_loop["equity_curve"], s6_trail_loop["trades"], initial_capital=initial
        ),
        "blend_70_30": compute_metrics(blend_trail_curve, [], initial_capital=initial),
    }

    base_years = year_slice_metrics(base_loop["equity_curve"], base_loop["trades"], initial_capital=initial)
    blend_years = year_slice_metrics(blend_curve, [], initial_capital=initial)

    y1_base_pass = 0
    y1_blend_pass = 0
    y1_detail: dict[str, Any] | None = None
    if run_y1 and not base_frame.empty:
        last_d = pd.Timestamp(base_frame["trade_date"].max()).date()
        windows = build_windows(last_d, years=1, count=3)
        per_w_base: list[dict[str, Any]] = []
        per_w_blend: list[dict[str, Any]] = []
        for w in windows:
            wb = slice_window(base_frame, w["start"], w["end"])
            ws = slice_window(window_df, w["start"], w["end"])
            bl = replay_book(wb, entry_provider=screener_entry_provider(), params=base_params)
            sl = replay_book(ws, entry_provider=s6_provider, params=base_params)
            bc = blend_equity_curves(bl["equity_curve"], sl["equity_curve"])
            bm = compute_metrics(bl["equity_curve"], bl["trades"], initial_capital=initial)
            vm = compute_metrics(bc, [], initial_capital=initial)
            per_w_base.append({"window": w["label"], "start": w["start"], "end": w["end"], "baseline": bm, "candidate": bm})
            per_w_blend.append({"window": w["label"], "start": w["start"], "end": w["end"], "baseline": bm, "candidate": vm})
        base_dec = decide_adoption(per_w_base, AdoptionRule())
        blend_dec = decide_adoption(per_w_blend, AdoptionRule())
        y1_base_pass = _pass_windows(base_dec)
        y1_blend_pass = _pass_windows(blend_dec)
        y1_detail = {"baseline": base_dec, "blend_70_30": blend_dec}

    criteria = evaluate_e1_criteria(
        baseline_arm=base_arm,
        blend_arm=blend_arm,
        baseline_years=base_years,
        blend_years=blend_years,
        y1_baseline_pass=y1_base_pass,
        y1_blend_pass=y1_blend_pass,
        y1_detail=y1_detail,
    )

    return {
        "ok": True,
        "stage": "e1",
        "plan": PLAN_DOC,
        "variant": v,
        "start": start_ts.date().isoformat(),
        "end": end_ts.date().isoformat(),
        "baseline": {"metrics": base_arm["metrics"], "review": base_arm["review"], "years": base_years},
        "s6_only": {
            "metrics": s6_arm["metrics"],
            "review": s6_arm["review"],
            "diagnostics": s6_arm["diagnostics"],
        },
        "blend_70_30": {"metrics": blend_arm["metrics"], "years": blend_years},
        "trail_tp_reference": trail_ref,
        "criteria": criteria,
        "environment": "SIMULATE",
        "liveTradingEnabled": False,
        "disclaimer": "Research only; not investment advice.",
    }


def _fmt_pct(x: Any, *, signed: bool = True) -> str:
    if x is None:
        return "—"
    try:
        v = float(x)
        if not math.isfinite(v):
            return "—"
        return f"{100.0 * v:+.2f}%" if signed else f"{100.0 * v:.2f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_num(x: Any, digits: int = 2) -> str:
    if x is None:
        return "—"
    try:
        v = float(x)
        if not math.isfinite(v):
            return "—"
        return f"{v:.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def render_e0_markdown(payload: Mapping[str, Any]) -> str:
    u = payload.get("universe") or {}
    lines = [
        "# S6 强势股 / 突破学校 — E0 事件研究结果",
        "",
        f"> 计划：`{payload.get('plan')}` · 区间 {payload.get('start')}~{payload.get('end')} · "
        f"可交易样本 {u.get('n_valid_fwd10')}（{u.get('n_days')} 交易日），"
        f"宇宙大涨率 {_fmt_pct(u.get('p_big_win'), signed=False)} / 大跌率 {_fmt_pct(u.get('p_big_loss'), signed=False)}",
        "",
        "## 汇总对照",
        "",
        "| 变体 | 事件数 | fwd5超额均值 | fwd10超额均值 | fwd10超额中位 | fwd10 NW t | P(≥+30%) | 同日宇宙≥30% | P(≤−10%) | 同日宇宙≤−10% | 大涨覆盖率 | 正超额年数 | E0 判定 |",
        "|------|--------|--------------|---------------|---------------|------------|----------|--------------|----------|---------------|-----------|-----------|---------|",
    ]

    def _row(label: str, s: Mapping[str, Any], verdict: str) -> str:
        c = s.get("criteria") or {}
        f_block = c.get("f") or {}
        pos_y = f"{f_block.get('positive_years', '—')}/{f_block.get('total_years', '—')}"
        return (
            f"| {label} | {s.get('n_events', 0)} | {_fmt_pct(s.get('fwd5_ex_mean'))} | "
            f"{_fmt_pct(s.get('fwd10_ex_mean'))} | {_fmt_pct(s.get('fwd10_ex_median'))} | "
            f"{_fmt_num(s.get('fwd10_nw_t'))} | {_fmt_pct(s.get('p_big_win'), signed=False)} | "
            f"{_fmt_pct(s.get('same_day_univ_p_big_win'), signed=False)} | "
            f"{_fmt_pct(s.get('p_big_loss'), signed=False)} | "
            f"{_fmt_pct(s.get('same_day_univ_p_big_loss'), signed=False)} | "
            f"{_fmt_pct(s.get('big_win_coverage'), signed=False)} | {pos_y} | {verdict} |"
        )

    for vid, s in (payload.get("variants") or {}).items():
        passed = bool((s.get("criteria") or {}).get("passed"))
        lines.append(_row(vid, s, "**通过**" if passed else "**不通过**"))
    if payload.get("lvrev_top"):
        lines.append(_row("lvrev≥0.80（对照）", payload["lvrev_top"], "—"))

    lines.append("")
    lines.append("## 六项标准与分年明细")
    lines.append("")
    for vid, s in (payload.get("variants") or {}).items():
        c = s.get("criteria") or {}
        a, b, cc, d, e, f = (c.get(k) or {} for k in ("a", "b", "c", "d", "e", "f"))
        lines.append(
            f"- **{vid}**：passed={c.get('passed')} · "
            f"(a)样本={a.get('n_events')}/最低年={a.get('min_year_events')} ok={a.get('ok')} · "
            f"(b)均值={_fmt_pct(b.get('fwd10_ex_mean'))}/NWt={_fmt_num(b.get('nw_t'))} ok={b.get('ok')} · "
            f"(c)中位={_fmt_pct(cc.get('fwd10_ex_median'))} ok={cc.get('ok')} · "
            f"(d)大涨倍={_fmt_num(d.get('ratio'))}x ok={d.get('ok')} · "
            f"(e)大跌倍={_fmt_num(e.get('ratio'))}x ok={e.get('ok')} · "
            f"(f)正年={f.get('positive_years')}/{f.get('total_years')} ok={f.get('ok')}"
        )
        by_y = s.get("by_year") or {}
        y_parts = [
            f"{y}: n={by_y[y].get('n_events')}, ex10={_fmt_pct(by_y[y].get('fwd10_ex_mean'))}"
            for y in sorted(by_y, key=int)
        ]
        lines.append(f"  - 分年：{' · '.join(y_parts)}")
        if vid == "first_board" and s.get("next_day_limit_up_miss_rate") is not None:
            lines.append(
                f"  - `first_board` 次日封板错过率：{_fmt_pct(s.get('next_day_limit_up_miss_rate'), signed=False)}"
            )
    lines.append("")
    return "\n".join(lines)


def render_e1_markdown(payload: Mapping[str, Any]) -> str:
    b = (payload.get("baseline") or {}).get("metrics") or {}
    s6 = (payload.get("s6_only") or {}).get("metrics") or {}
    bl = (payload.get("blend_70_30") or {}).get("metrics") or {}
    diag = (payload.get("s6_only") or {}).get("diagnostics") or {}
    c = payload.get("criteria") or {}
    verdict = "**通过**" if c.get("passed") else "**不通过**"
    lines = [
        f"# S6 强势股 / 突破学校 — E1 组合回测（{payload.get('variant')}）",
        "",
        f"> 计划：`{payload.get('plan')}` · 区间 {payload.get('start')}~{payload.get('end')} · 判定：{verdict}",
        "",
        "| 臂 | 总收益 | MaxDD | 夏普 | 胜率 |",
        "|----|--------|-------|------|------|",
        f"| baseline | {_fmt_pct(b.get('total_return'))} | {_fmt_pct(b.get('max_drawdown'))} | {_fmt_num(b.get('sharpe'), 3)} | {_fmt_pct(b.get('win_rate'), signed=False)} |",
        f"| s6_only | {_fmt_pct(s6.get('total_return'))} | {_fmt_pct(s6.get('max_drawdown'))} | {_fmt_num(s6.get('sharpe'), 3)} | {_fmt_pct(s6.get('win_rate'), signed=False)} |",
        f"| blend_70_30 | {_fmt_pct(bl.get('total_return'))} | {_fmt_pct(bl.get('max_drawdown'))} | {_fmt_num(bl.get('sharpe'), 3)} | — |",
        "",
        f"- S6 诊断：成交 {diag.get('n_trades')} 笔 · 平均持仓 {_fmt_num(diag.get('avg_held_days'), 1)} 天 · "
        f"年化换手 {_fmt_num(diag.get('turnover_per_year'), 1)} · "
        f"平均成交占比 {_fmt_pct(diag.get('avg_capacity_ratio'), signed=False)} · "
        f"次日封板错过率 {_fmt_pct(diag.get('next_day_limit_up_miss_rate'), signed=False)}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    from .adoption_gate_cli import _last_bar_date
    from .backtest_cli import (
        ENV_DB,
        filter_universe,
        load_engine_bars,
        load_engine_industry,
        load_engine_names,
    )
    from .shadow_board.backtest import prepare_shadow_frame

    p = argparse.ArgumentParser(
        prog="stock-platform-breakout-study",
        description="S6 强势股 / 突破学校离线研究（E0 事件研究 / E1 组合回测）；只读 market.db，SIMULATE。",
    )
    p.add_argument("--stage", choices=["e0", "e1"], default="e0")
    p.add_argument(
        "--variant",
        default="all",
        help=f"变体名（{', '.join(VARIANTS)} 或 all；e1 须指定单个或逗号分隔）",
    )
    p.add_argument("--db", default=None, help=f"只读 market.db（或 env {ENV_DB}）")
    p.add_argument("--start", default="2021-01-04")
    p.add_argument("--end", default=None)
    p.add_argument("--initial-capital", type=float, default=50000.0)
    p.add_argument("--max-positions", type=int, default=15)
    p.add_argument("--max-picks-per-day", type=int, default=8)
    p.add_argument("--skip-y1", action="store_true")
    p.add_argument("--out-dir", default="local/breakout_study")
    args = p.parse_args(argv)

    db = (args.db or os.environ.get(ENV_DB, "")).strip()
    if not db or not Path(db).is_file():
        print(f"[fail] market.db 不可用：{db or '未设置 ' + ENV_DB}", file=sys.stderr)
        return 2
    end = (args.end or "").strip() or _last_bar_date(db)
    if not end:
        print("[fail] daily_price 无数据", file=sys.stderr)
        return 2

    if str(args.variant).strip().lower() == "all":
        variants = list(VARIANTS)
    else:
        variants = [v.strip().lower() for v in str(args.variant).split(",") if v.strip()]
        bad = [v for v in variants if v not in VARIANTS]
        if bad:
            print(f"[fail] 未知变体 {bad}；可选 {list(VARIANTS)}", file=sys.stderr)
            return 2

    # Warmup 270 calendar days (~180 trading days) so listed_days >= 120 and
    # 65-day rolling windows are full on start date.
    load_start = (date.fromisoformat(args.start) - timedelta(days=270)).isoformat()
    print(f"[db] {db}  区间 {args.start}~{end}（预热自 {load_start}）", file=sys.stderr)
    bars = filter_universe(load_engine_bars(db, start=load_start, end=end, with_amount=True))
    if bars.empty:
        print("[fail] 区间内无行情", file=sys.stderr)
        return 2
    try:
        industry = load_engine_industry(db)
    except KeyError:
        industry = None
    names = load_engine_names(db)

    # Keep warmup rows inside feats_full so compute_breakout_features sees full
    # 120-day listing history and 65-day rolling windows before start.
    feats_full = prepare_shadow_frame(bars, start=None, end=end, industry_map=industry)
    if "vol" in bars.columns and "vol" not in feats_full.columns:
        vol_df = bars[["code", "date", "vol"]].copy()
        vol_df["trade_date"] = pd.to_datetime(vol_df["date"]).dt.normalize()
        feats_full = feats_full.merge(
            vol_df[["code", "trade_date", "vol"]],
            on=["code", "trade_date"],
            how="left",
        )
    print(
        f"[feats] rows={len(feats_full)} days={feats_full['trade_date'].nunique()}",
        file=sys.stderr,
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.stage == "e0":
        payload = run_e0_study(
            feats_full,
            start=args.start,
            end=end,
            variants=variants,
            name_map=names,
        )
        payload["db"] = str(db)
        md = render_e0_markdown(payload)
        print(md)
        (out_dir / "e0.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        (out_dir / "e0.md").write_text(md, encoding="utf-8")
        print(f"[write] {out_dir / 'e0.json'}", file=sys.stderr)
        return 0

    # Stage E1
    e1_params = ReplayParams(
        initial_capital=args.initial_capital,
        max_positions=args.max_positions,
        max_picks_per_day=args.max_picks_per_day,
        exit_policy=ExitPolicy(),
    )
    for vid in variants:
        payload = run_e1_study(
            feats_full,
            variant=vid,
            start=args.start,
            end=end,
            params=e1_params,
            name_map=names,
            run_y1=not args.skip_y1,
        )
        payload["db"] = str(db)
        md = render_e1_markdown(payload)
        print(md)
        (out_dir / f"e1_{vid}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        (out_dir / f"e1_{vid}.md").write_text(md, encoding="utf-8")
        print(f"[write] {out_dir / f'e1_{vid}.json'}", file=sys.stderr)
    return 0


__all__ = [
    "BLEND_LVREV_WEIGHT",
    "BLEND_S6_WEIGHT",
    "E0_BIG_LOSS_MAX_MULT",
    "E0_BIG_LOSS_THRESHOLD",
    "E0_BIG_WIN_MULT",
    "E0_BIG_WIN_THRESHOLD",
    "E0_MIN_EVENTS_PER_YEAR",
    "E0_MIN_EVENTS_TOTAL",
    "E0_MIN_NW_T",
    "E0_MIN_POSITIVE_YEARS",
    "E1_MAX_MDD_WORSE_PP",
    "attach_forward_returns",
    "blend_equity_curves",
    "evaluate_e0_criteria",
    "evaluate_e1_criteria",
    "main",
    "newey_west_tstat",
    "render_e0_markdown",
    "render_e1_markdown",
    "run_e0_study",
    "run_e1_study",
]


if __name__ == "__main__":
    raise SystemExit(main())
