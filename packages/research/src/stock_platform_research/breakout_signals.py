"""Momentum / breakout school signals (S6, shadow experiment).

Plan: ``docs/plans/momentum-breakout-school.md`` (§2 & §4).
Pure functions only: no SQLite, no network, no mutation of
``backtest.compute_features`` or ``panel._compute_features``.
A-share stocks only; SIMULATE only; ``liveTradingEnabled=False``.
"""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import pandas as pd

from .book_replay import EntryCandidate, EntryContext, EntryProvider
from .portfolio import is_fund, norm_code
from .rules import is_limit_up, limit_pct

#: Pre-registered variants (N = 3). Parameters below are frozen — never searched.
VARIANTS: tuple[str, ...] = ("base_breakout", "breakout_regime", "first_board")

MIN_LISTED_DAYS: int = 120
AMOUNT_FLOOR: float = 100_000_000.0  # 1 亿元

BREAKOUT_WINDOW: int = 60
MAX_RANGE60: float = 0.25
AMT_SHORT_WINDOW: int = 5
AMT_LONG_WINDOW: int = 60
MIN_AMT_SURGE: float = 1.5
MAX_CHG20_BREAKOUT: float = 0.25
BREAKOUT_LIMIT_EPS_PP: float = 0.5

FIRST_BOARD_LIMIT_EPS_PP: float = 0.2
FIRST_BOARD_LOOKBACK: int = 20
MAX_CHG20_FIRST_BOARD: float = 0.15

REGIME_ALLOWED: frozenset[str] = frozenset({"strong", "mid"})

_SIGNAL_COLS: tuple[str, ...] = ("code", "trade_date", "variant", "rank_key")
_PRECOMPUTED_MARKER_COLS: frozenset[str] = frozenset(
    {
        "passes_common",
        "hi60_prev",
        "range60",
        "amt_surge",
        "chg20",
        "chg20_prev",
        "limit_up_05",
        "limit_up",
        "had_limit_up_20",
    }
)


def is_bse_code(code: Any) -> bool:
    """Beijing Stock Exchange codes (``.BJ`` suffix or 4xxxxx / 8xxxxx / 92xxxx)."""
    raw = str(code or "").strip().upper()
    if raw.endswith(".BJ"):
        return True
    bare = norm_code(raw)
    return bare.startswith(("4", "8", "92"))


def is_st_name(name: Any) -> bool:
    """ST / *ST risk-warning check (aligned with ``shadow_board.round2._is_st``)."""
    return "ST" in str(name or "").upper()


def _resolve_is_st(
    codes: pd.Series,
    names: pd.Series | None,
    name_map: Mapping[str, str] | None,
) -> pd.Series:
    if names is not None:
        from_col = names.fillna("").astype(str).map(is_st_name)
    else:
        from_col = pd.Series(False, index=codes.index, dtype=bool)
    if not name_map:
        return from_col
    norm_lookup: dict[str, str] = {}
    for k, v in name_map.items():
        if v:
            norm_lookup[str(k)] = str(v)
            norm_lookup[norm_code(k)] = str(v)
    mapped_raw = codes.astype(str).map(lambda c: norm_lookup.get(c) or norm_lookup.get(norm_code(c)) or "")
    from_map = mapped_raw.map(is_st_name)
    return from_col | from_map


def _limit_threshold_pp(codes: pd.Series, st_flags: pd.Series) -> pd.Series:
    """Board price-limit threshold in percent points via :func:`rules.limit_pct`."""
    pairs = pd.DataFrame({"code": codes.astype(str), "is_st": st_flags.astype(bool)})
    unique_pairs = pairs.drop_duplicates()
    lookup: dict[tuple[str, bool], float] = {
        (row.code, bool(row.is_st)): limit_pct(row.code, is_st=bool(row.is_st)) * 100.0
        for row in unique_pairs.itertuples(index=False)
    }
    return pd.Series(
        [lookup[(c, bool(s))] for c, s in zip(pairs["code"], pairs["is_st"])],
        index=codes.index,
        dtype="float64",
    )


def compute_breakout_features(
    frame: pd.DataFrame,
    *,
    name_map: Mapping[str, str] | None = None,
    min_listed_days: int = MIN_LISTED_DAYS,
) -> pd.DataFrame:
    """Compute S6 breakout features strictly inside this module (PIT-safe).

    Does not mutate ``frame`` and does not alter ``backtest.compute_features``.
    Expects ``pct_chg`` in **percent points** (the ``rules.is_limit_up`` contract,
    which ``compute_features(..., pct_scale="auto")`` already produces).
    """
    if frame is None or frame.empty:
        return pd.DataFrame()

    df = frame.copy()
    if "trade_date" not in df.columns:
        if "date" not in df.columns:
            raise ValueError("frame must contain 'trade_date' or 'date'")
        df["trade_date"] = pd.to_datetime(df["date"]).dt.normalize()
    else:
        df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.normalize()

    if "code" not in df.columns or "close" not in df.columns:
        raise ValueError("frame must contain 'code' and 'close'")

    df = df.sort_values(["code", "trade_date"], kind="mergesort").reset_index(drop=True)

    codes = df["code"].astype(str)
    close = pd.to_numeric(df["close"], errors="coerce").astype("float64")
    pct_chg = (
        pd.to_numeric(df["pct_chg"], errors="coerce").astype("float64")
        if "pct_chg" in df.columns
        else pd.Series(np.nan, index=df.index, dtype="float64")
    )
    has_amount = "amount" in df.columns
    amount = (
        pd.to_numeric(df["amount"], errors="coerce").astype("float64")
        if has_amount
        else pd.Series(np.nan, index=df.index, dtype="float64")
    )
    has_vol = "vol" in df.columns
    vol = (
        pd.to_numeric(df["vol"], errors="coerce").astype("float64")
        if has_vol
        else pd.Series(np.nan, index=df.index, dtype="float64")
    )

    # Preserve caller-provided listed_days (e.g. from pre-window full history) if present.
    if "listed_days" in df.columns:
        listed_days = pd.to_numeric(df["listed_days"], errors="coerce").fillna(0).astype("int64")
    else:
        listed_days = df.groupby("code", sort=False).cumcount() + 1

    names_col = df["name"] if "name" in df.columns else None
    is_st = _resolve_is_st(codes, names_col, name_map)
    unique_codes = codes.drop_duplicates()
    fund_lookup = {c: is_fund(c) for c in unique_codes}
    bse_lookup = {c: is_bse_code(c) for c in unique_codes}
    is_stock_a = ~(codes.map(fund_lookup).astype(bool) | codes.map(bse_lookup).astype(bool))

    # Suspended detection: close <= 0 / NaN, or vol <= 0 / NaN (when vol present),
    # or amount <= 0 / NaN (when amount present).
    not_suspended = close.notna() & (close > 0.0)
    if has_vol:
        not_suspended = not_suspended & vol.notna() & (vol > 0.0)
    if has_amount:
        not_suspended = not_suspended & amount.notna() & (amount > 0.0)

    is_tradable = is_stock_a & (~is_st) & (listed_days >= int(min_listed_days)) & not_suspended
    # Capacity floor: amount >= 1e8; missing column / NaN is fail-closed.
    passes_common = is_tradable & amount.notna() & (amount >= AMOUNT_FLOOR)

    # Rolling price features (PIT-safe: strictly <= t, prior window strictly <= t-1).
    g_close = close.groupby(df["code"], sort=False)
    close_prev1 = g_close.shift(1)
    hi60_prev = (
        close_prev1.groupby(df["code"], sort=False)
        .rolling(BREAKOUT_WINDOW, min_periods=BREAKOUT_WINDOW)
        .max()
        .reset_index(level=0, drop=True)
    )
    lo60_prev = (
        close_prev1.groupby(df["code"], sort=False)
        .rolling(BREAKOUT_WINDOW, min_periods=BREAKOUT_WINDOW)
        .min()
        .reset_index(level=0, drop=True)
    )
    range60 = pd.Series(np.nan, index=df.index, dtype="float64")
    valid_lo = lo60_prev.notna() & (lo60_prev > 0.0) & hi60_prev.notna()
    range60.loc[valid_lo] = hi60_prev.loc[valid_lo] / lo60_prev.loc[valid_lo] - 1.0

    # Rolling volume/amount surge: mean(amount[t-4..t]) / mean(amount[t-64..t-5]).
    g_amt = amount.groupby(df["code"], sort=False)
    amt5 = (
        g_amt.rolling(AMT_SHORT_WINDOW, min_periods=AMT_SHORT_WINDOW)
        .mean()
        .reset_index(level=0, drop=True)
    )
    amt_shift5 = g_amt.shift(AMT_SHORT_WINDOW)
    amt60_prev5 = (
        amt_shift5.groupby(df["code"], sort=False)
        .rolling(AMT_LONG_WINDOW, min_periods=AMT_LONG_WINDOW)
        .mean()
        .reset_index(level=0, drop=True)
    )
    amt_surge = pd.Series(np.nan, index=df.index, dtype="float64")
    valid_amt = amt60_prev5.notna() & (amt60_prev5 > 0.0) & amt5.notna()
    amt_surge.loc[valid_amt] = amt5.loc[valid_amt] / amt60_prev5.loc[valid_amt]

    # 20-day return: chg20 = close[t]/close[t-20] - 1; chg20_prev = chg20[t-1].
    close_prev20 = g_close.shift(20)
    chg20 = pd.Series(np.nan, index=df.index, dtype="float64")
    valid_c20 = close_prev20.notna() & (close_prev20 > 0.0) & close.notna()
    chg20.loc[valid_c20] = close.loc[valid_c20] / close_prev20.loc[valid_c20] - 1.0
    chg20_prev = chg20.groupby(df["code"], sort=False).shift(1)

    # Price-limit flags via rules.limit_pct (same thresholds as rules.is_limit_up).
    limit_pp = _limit_threshold_pp(codes, is_st)
    limit_up_05 = pct_chg.notna() & (pct_chg >= limit_pp - BREAKOUT_LIMIT_EPS_PP)
    limit_up = pct_chg.notna() & (pct_chg >= limit_pp - FIRST_BOARD_LIMIT_EPS_PP)

    # Prior 20 trading days had any limit-up (fail-closed when < 20 prior bars).
    lu_prev1 = limit_up.astype("float64").groupby(df["code"], sort=False).shift(1)
    prior_lu_max = (
        lu_prev1.groupby(df["code"], sort=False)
        .rolling(FIRST_BOARD_LOOKBACK, min_periods=FIRST_BOARD_LOOKBACK)
        .max()
        .reset_index(level=0, drop=True)
    )
    # True if any prior limit-up OR insufficient prior history (<20 bars).
    had_limit_up_20 = prior_lu_max.isna() | (prior_lu_max > 0.0)

    df["listed_days"] = listed_days
    df["is_st"] = is_st
    df["is_tradable"] = is_tradable
    df["passes_common"] = passes_common
    df["hi60_prev"] = hi60_prev
    df["lo60_prev"] = lo60_prev
    df["range60"] = range60
    df["amt_surge"] = amt_surge
    df["chg20"] = chg20
    df["chg20_prev"] = chg20_prev
    df["limit_pp"] = limit_pp
    df["limit_up_05"] = limit_up_05
    df["limit_up"] = limit_up
    df["had_limit_up_20"] = had_limit_up_20
    return df


def _base_breakout_mask(df: pd.DataFrame) -> pd.Series:
    close = pd.to_numeric(df["close"], errors="coerce")
    pct_chg = pd.to_numeric(df["pct_chg"], errors="coerce")
    return (
        df["passes_common"].astype(bool)
        & df["hi60_prev"].notna()
        & close.notna()
        & (close >= df["hi60_prev"])
        & df["range60"].notna()
        & (df["range60"] <= MAX_RANGE60)
        & df["amt_surge"].notna()
        & (df["amt_surge"] >= MIN_AMT_SURGE)
        & df["chg20"].notna()
        & (df["chg20"] <= MAX_CHG20_BREAKOUT)
        & pct_chg.notna()
        & (~df["limit_up_05"].astype(bool))
    )


def _first_board_mask(df: pd.DataFrame) -> pd.Series:
    return (
        df["passes_common"].astype(bool)
        & df["limit_up"].astype(bool)
        & (~df["had_limit_up_20"].astype(bool))
        & df["chg20_prev"].notna()
        & (df["chg20_prev"] <= MAX_CHG20_FIRST_BOARD)
    )


def generate_breakout_signals(
    frame: pd.DataFrame,
    *,
    variant: str,
    name_map: Mapping[str, str] | None = None,
    regime_map: Mapping[str, bool] | None = None,
    min_listed_days: int = MIN_LISTED_DAYS,
    precomputed: bool = False,
) -> pd.DataFrame:
    """Generate S6 signals for one pre-registered variant.

    Returns a DataFrame with columns ``(code, trade_date, variant, rank_key)``,
    sorted by ``trade_date`` asc, ``rank_key`` desc, ``code`` asc.
    """
    v = str(variant or "").strip().lower()
    if v not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")
    if frame is None or frame.empty:
        return pd.DataFrame(columns=list(_SIGNAL_COLS))

    if precomputed and _PRECOMPUTED_MARKER_COLS.issubset(frame.columns):
        df = frame
    else:
        df = compute_breakout_features(
            frame,
            name_map=name_map,
            min_listed_days=min_listed_days,
        )
    if df.empty:
        return pd.DataFrame(columns=list(_SIGNAL_COLS))

    if v == "base_breakout":
        mask = _base_breakout_mask(df)
        rank_col = "amt_surge"
    elif v == "breakout_regime":
        mask = _base_breakout_mask(df)
        if regime_map is None:
            from .lvrev_enhancement import build_lvrev_regime_map

            regime_map = build_lvrev_regime_map(df, name_map=name_map)
        day_strs = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
        regime_ok = day_strs.map(lambda d: bool(regime_map.get(d, False))).astype(bool)
        mask = mask & regime_ok
        rank_col = "amt_surge"
    else:  # first_board
        mask = _first_board_mask(df)
        rank_col = "amount"

    hits = df.loc[mask, ["code", "trade_date", rank_col]].copy()
    if hits.empty:
        return pd.DataFrame(columns=list(_SIGNAL_COLS))

    hits = hits.rename(columns={rank_col: "rank_key"})
    hits["variant"] = v
    hits["rank_key"] = pd.to_numeric(hits["rank_key"], errors="coerce").astype("float64")
    hits = hits.sort_values(
        ["trade_date", "rank_key", "code"],
        ascending=[True, False, True],
        kind="mergesort",
    ).reset_index(drop=True)
    return hits[list(_SIGNAL_COLS)]


def breakout_entry_provider(
    variant: str,
    *,
    signals: pd.DataFrame | None = None,
    full_feats: pd.DataFrame | None = None,
    name_map: Mapping[str, str] | None = None,
    regime_map: Mapping[str, bool] | None = None,
    min_listed_days: int = MIN_LISTED_DAYS,
) -> EntryProvider:
    """``book_replay`` entry provider for S6 breakout variants.

    Signature aligns with :func:`book_replay.screener_entry_provider`.
    Signals are ordered by ``rank_key`` descending; the shared ``replay_book``
    loop enforces held-code filtering, ``max_picks_per_day``, price-limit seals
    (:func:`rules.is_limit_up`), cooldown, and lot rounding.
    """
    v = str(variant or "").strip().lower()
    if v not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")

    if signals is None and full_feats is not None:
        signals = generate_breakout_signals(
            full_feats,
            variant=v,
            name_map=name_map,
            regime_map=regime_map,
            min_listed_days=min_listed_days,
        )

    by_day: dict[str, list[tuple[str, float]]] | None = None
    if signals is not None:
        by_day = {}
        if not signals.empty:
            sig = signals.copy()
            sig["_day"] = pd.to_datetime(sig["trade_date"]).dt.strftime("%Y-%m-%d")
            for day_str, grp in sig.groupby("_day", sort=False):
                grp_sorted = grp.sort_values(
                    ["rank_key", "code"],
                    ascending=[False, True],
                    kind="mergesort",
                )
                by_day[str(day_str)] = [
                    (str(c), float(rk))
                    for c, rk in zip(grp_sorted["code"], grp_sorted["rank_key"])
                ]

    def _provider(ctx: EntryContext) -> list[EntryCandidate]:
        frame = ctx.frame
        if frame is None or frame.empty:
            return []

        if by_day is not None:
            ranked = by_day.get(ctx.day)
            if not ranked:
                return []
        else:
            day_sigs = generate_breakout_signals(
                frame,
                variant=v,
                name_map=name_map,
                regime_map=regime_map,
                min_listed_days=min_listed_days,
                precomputed=_PRECOMPUTED_MARKER_COLS.issubset(frame.columns),
            )
            if day_sigs.empty:
                return []
            ranked = [
                (str(c), float(rk))
                for c, rk in zip(day_sigs["code"], day_sigs["rank_key"])
            ]

        row_by_code: dict[str, tuple[float, Any]] = {}
        has_pct = "pct_chg" in frame.columns
        pct_iter = frame["pct_chg"] if has_pct else [None] * len(frame)
        for code, close, pct in zip(frame["code"], frame["close"], pct_iter):
            row_by_code[str(code)] = (float(close), pct)

        out: list[EntryCandidate] = []
        for code, rk in ranked:
            hit = row_by_code.get(code)
            if hit is None:
                continue
            px, pct = hit
            out.append(
                {
                    "code": code,
                    "close": px,
                    "pct_chg": pct,
                    "rank_key": rk,
                    "variant": v,
                }
            )
        return out

    return _provider


__all__ = [
    "AMOUNT_FLOOR",
    "AMT_LONG_WINDOW",
    "AMT_SHORT_WINDOW",
    "BREAKOUT_LIMIT_EPS_PP",
    "BREAKOUT_WINDOW",
    "FIRST_BOARD_LIMIT_EPS_PP",
    "FIRST_BOARD_LOOKBACK",
    "MAX_CHG20_BREAKOUT",
    "MAX_CHG20_FIRST_BOARD",
    "MAX_RANGE60",
    "MIN_AMT_SURGE",
    "MIN_LISTED_DAYS",
    "REGIME_ALLOWED",
    "VARIANTS",
    "breakout_entry_provider",
    "compute_breakout_features",
    "generate_breakout_signals",
    "is_bse_code",
    "is_limit_up",
    "is_st_name",
    "limit_pct",
]
