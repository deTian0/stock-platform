"""Strategy tracks (ADR 0100) unit, config-consistency, and default-path regression tests."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from stock_platform_research.batch import score_cross_section
from stock_platform_research.brief import build_premarket_brief
from stock_platform_research.daily_cli import main as daily_main
from stock_platform_research.daily_digest import build_digest_text
from stock_platform_research.daily_pipeline import run_daily_pipeline
from stock_platform_research.lvrev import W_DEFAULT, W_S2
from stock_platform_research.lvrev_enhancement import run_lvrev_variant
from stock_platform_research.persistence import open_brief_repository
from stock_platform_research.rules import ExitPolicy
from stock_platform_research.strategy_config import (
    StrategyConfig,
    default_strategy_config_dir,
    list_strategy_configs,
    load_strategy_config,
)
from stock_platform_research.strategy_tracks import (
    DEFAULT_TRACK,
    TRACK_IDS,
    TRACKS,
    ensure_momentum,
    get_track,
    list_tracks,
    resolve_track_id,
    run_track,
)


def _synth_bars(symbol: str, asof: date, n: int = 70, base: float = 10.0) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    d = asof
    closes: list[tuple[date, float]] = []
    while len(closes) < n:
        if d.weekday() < 5:
            idx = n - len(closes)
            px = base + 0.02 * idx + (0.15 if idx % 7 == 0 else 0.0)
            closes.append((d, px))
        d -= timedelta(days=1)
    closes.reverse()
    for day, px in closes:
        rows.append(
            {
                "symbol": symbol,
                "date": day.isoformat(),
                "open": px * 0.99,
                "high": px * 1.01,
                "low": px * 0.98,
                "close": px,
                "volume": 1_000_000,
                "amount": px * 1_000_000,
            }
        )
    return rows


class _ReplayStubProvider:
    def __init__(self, by_sym: dict[str, list[dict[str, Any]]]) -> None:
        self.by_sym = by_sym

    def get_daily(self, symbols, *, start=None, end=None, asset_type="stock"):
        out = []
        for sym in symbols:
            for row in self.by_sym.get(sym, []):
                day = date.fromisoformat(str(row["date"])[:10])
                if start and day < start:
                    continue
                if end and day > end:
                    continue
                out.append(row)
        return out


def _synth_feats(n_days: int = 35) -> pd.DataFrame:
    dates = pd.bdate_range("2026-01-05", periods=n_days)
    rows: list[dict[str, Any]] = []
    specs = [
        ("600519", 100.0, 0.008, 0.12, -0.06),
        ("000001", 12.0, 0.003, 0.25, -0.02),
        ("000333", 50.0, -0.002, 0.35, 0.05),
    ]
    for code, base, drift, vol20, rev_chg in specs:
        px = base
        for i, dt in enumerate(dates):
            step = drift if i < 20 else -0.012
            px = max(1.0, px * (1.0 + step))
            rows.append(
                {
                    "trade_date": dt,
                    "code": code,
                    "open": px * 0.995,
                    "high": px * 1.01,
                    "low": px * 0.99,
                    "close": px,
                    "pct_chg": step * 100.0,
                    "amount": 1e8,
                    "vol20": vol20,
                    "rev_chg": rev_chg,
                    "ma20": px * 0.98,
                    "ma60": px * 0.95,
                    "trend_up": True,
                }
            )
    return pd.DataFrame(rows)


def test_resolve_track_id_canonical_aliases_labels_and_errors() -> None:
    assert resolve_track_id(None) == DEFAULT_TRACK == "baseline"
    assert resolve_track_id("") == "baseline"
    assert resolve_track_id("   ") == "baseline"

    assert resolve_track_id("baseline") == "baseline"
    assert resolve_track_id("ATTACK") == "attack"
    assert resolve_track_id("  Defense ") == "defense"

    assert resolve_track_id("trail_tp") == "attack"
    assert resolve_track_id("trail-tp") == "attack"
    assert resolve_track_id("aggressive") == "attack"
    assert resolve_track_id("mom30") == "defense"
    assert resolve_track_id("mom-30") == "defense"
    assert resolve_track_id("defensive") == "defense"

    assert resolve_track_id("基线档") == "baseline"
    assert resolve_track_id("进攻档") == "attack"
    assert resolve_track_id("防守档") == "defense"

    with pytest.raises(ValueError, match="unknown track"):
        resolve_track_id("nonexistent_track")


def test_track_spec_policy_and_weights_return_independent_copies() -> None:
    for tid in TRACK_IDS:
        spec = get_track(tid)
        p1 = spec.policy()
        p2 = spec.policy()
        assert p1 == p2
        assert p1 is not p2

        w1 = spec.weights_dict()
        w2 = spec.weights_dict()
        w1["vol"] = 999.0
        assert w2["vol"] != 999.0
        assert spec.weights["vol"] != 999.0

    assert get_track("baseline").policy() == ExitPolicy()
    assert get_track("defense").policy() == ExitPolicy()
    assert get_track("attack").policy() == ExitPolicy(trail_tp=True)
    # Factory default ExitPolicy must remain unchanged (trail_tp=False).
    assert ExitPolicy().trail_tp is False


def test_list_tracks_metadata_and_order() -> None:
    items = list_tracks()
    assert [it["id"] for it in items] == list(TRACK_IDS)
    assert items[0]["id"] == "baseline"
    assert items[0]["isDefault"] is True
    assert all(it["isDefault"] is False for it in items[1:])


def test_ensure_momentum_non_destructive_and_idempotent() -> None:
    assert ensure_momentum(None) is None
    empty = pd.DataFrame(columns=["code", "close"])
    assert ensure_momentum(empty).empty

    df = _synth_feats(15)
    assert "momentum" not in df.columns
    enriched = ensure_momentum(df)
    assert "momentum" not in df.columns
    assert "momentum" in enriched.columns
    # Row 10 of first symbol should equal close[10] / close[0] - 1.
    g = enriched[enriched["code"] == "600519"].reset_index(drop=True)
    assert pd.isna(g.loc[9, "momentum"])
    expected = g.loc[10, "close"] / g.loc[0, "close"] - 1.0
    assert g.loc[10, "momentum"] == pytest.approx(expected)

    # Already has momentum -> returns same object without recomputing.
    same = ensure_momentum(enriched)
    assert same is enriched


def test_run_track_tags_and_baseline_parity() -> None:
    feats = ensure_momentum(_synth_feats(35))
    base_ref = run_lvrev_variant(feats, variant="baseline", weights=dict(W_DEFAULT))
    base_track = run_track(feats, track=None)

    assert base_track["track"] == "baseline"
    assert base_track["trackLabel"] == "基线档"
    assert base_track["trackExit"] == {"factory": True}
    assert base_track["liveTradingEnabled"] is False
    assert base_track["final_equity"] == pytest.approx(base_ref["final_equity"])
    assert base_track["trades"] == base_ref["trades"]
    assert base_track["equity_curve"] == base_ref["equity_curve"]
    assert base_track["metrics"] == base_ref["metrics"]

    atk = run_track(feats, track="attack")
    assert atk["track"] == "attack"
    assert atk["trackExit"] == {"trail_tp": True}
    assert atk["liveTradingEnabled"] is False

    defn = run_track(feats, track="defense")
    assert defn["track"] == "defense"
    assert defn["trackWeights"] == pytest.approx(dict(W_S2))
    assert defn["trackExit"] == {"factory": True}
    assert defn["liveTradingEnabled"] is False


def test_packaged_track_json_configs_match_registry() -> None:
    packaged_ids = {c["id"] for c in list_strategy_configs()}
    for cfg_id, expected_track in [
        ("lvrev-attack-v1", "attack"),
        ("lvrev-defense-v1", "defense"),
    ]:
        assert cfg_id in packaged_ids
        cfg = load_strategy_config(default_strategy_config_dir() / f"{cfg_id}.json")
        spec = TRACKS[expected_track]
        assert cfg.track == spec.id
        assert cfg.min_pick_score == pytest.approx(spec.min_pick_score)
        assert cfg.weights == pytest.approx(spec.weights_dict())
        assert cfg.exit == dict(spec.exit)
        assert cfg.exit_policy == spec.policy()
        # Each access yields a fresh ExitPolicy.
        assert cfg.exit_policy is not cfg.exit_policy


def test_strategy_config_exit_parsing_ignores_unknown_keys() -> None:
    cfg = StrategyConfig.from_mapping(
        {
            "id": "custom-exit",
            "version": "1",
            "weights": {"vol": 0.5, "rev": 0.5},
            "exit": {"trail_tp": True, "unknown_knob": 123, "min_hold": 30},
            "track": "attack",
        }
    )
    assert cfg.exit == {"trail_tp": True, "min_hold": 30}
    assert cfg.exit_policy == ExitPolicy(trail_tp=True, min_hold=30)
    assert cfg.track == "attack"
    d = cfg.to_dict()
    assert d["exit"] == {"trail_tp": True, "min_hold": 30}
    assert d["track"] == "attack"

    empty_cfg = StrategyConfig.from_mapping({"id": "plain", "weights": {"vol": 0.5, "rev": 0.5}})
    assert empty_cfg.exit == {}
    assert empty_cfg.exit_policy == ExitPolicy()
    assert asdict(empty_cfg.exit_policy) == asdict(ExitPolicy())


def test_default_path_regression_score_brief_pipeline_and_digest(tmp_path: Path) -> None:
    """Omitting track/weights must stay bit-identical to pre-ADR-0100 baseline."""
    panel_no_mom = pd.DataFrame(
        [
            {
                "symbol": "600519",
                "trade_date": "2026-09-02",
                "close": 1500.0,
                "amount": 5e8,
                "vol20": 0.15,
                "rev_chg": -0.05,
                "ma20": 1510.0,
                "ma60": 1480.0,
                "trend_up": True,
            },
            {
                "symbol": "000001",
                "trade_date": "2026-09-02",
                "close": 12.0,
                "amount": 2e8,
                "vol20": 0.30,
                "rev_chg": 0.04,
                "ma20": 12.1,
                "ma60": 11.8,
                "trend_up": True,
            },
        ]
    )
    panel_with_mom = panel_no_mom.assign(momentum=[0.08, -0.03])

    s_default = score_cross_section(panel_no_mom, apply_gates=False)
    s_with_mom = score_cross_section(panel_with_mom, apply_gates=False, weights=None)
    assert list(s_default["symbol"]) == list(s_with_mom["symbol"])
    assert list(s_default["composite_score"]) == pytest.approx(list(s_with_mom["composite_score"]))

    b_no_mom = build_premarket_brief(
        panel=panel_no_mom, asof=date(2026, 9, 2), top_n=2, rankings=False
    )
    b_with_mom = build_premarket_brief(
        panel=panel_with_mom, asof=date(2026, 9, 2), top_n=2, rankings=False, weights=None
    )
    assert b_no_mom["factorWeights"] is None
    assert b_with_mom["factorWeights"] is None
    assert b_no_mom["picks"] == b_with_mom["picks"]

    # Pipeline: track=None vs track="baseline" produce identical picks and digest.
    asof = date(2026, 9, 2)
    provider = _ReplayStubProvider(
        {
            "600519": _synth_bars("600519", asof, base=100.0),
            "000001": _synth_bars("000001", asof, base=10.0),
        }
    )
    r_none = run_daily_pipeline(
        asof=asof,
        provider=provider,
        out_dir=tmp_path / "none",
        symbols=["600519", "000001"],
        datasets=["daily"],
        top_n=2,
        db_url=str(tmp_path / "none.db"),
    )
    r_base = run_daily_pipeline(
        asof=asof,
        provider=provider,
        out_dir=tmp_path / "base",
        symbols=["600519", "000001"],
        datasets=["daily"],
        top_n=2,
        db_url=str(tmp_path / "base.db"),
        track="baseline",
    )
    assert r_none.ok and r_base.ok
    p_none = json.loads(Path(r_none.brief_path).read_text(encoding="utf-8"))
    p_base = json.loads(Path(r_base.brief_path).read_text(encoding="utf-8"))
    assert p_none["track"] == p_base["track"] == "baseline"
    assert p_none["factorWeights"] is None
    assert p_none["picks"] == p_base["picks"]

    rec_none = open_brief_repository(tmp_path / "none.db").get_by_asof(asof.isoformat())
    rec_base = open_brief_repository(tmp_path / "base.db").get_by_asof(asof.isoformat())
    assert rec_none is not None and rec_base is not None
    assert build_digest_text(rec_none, hits_repo=None) == build_digest_text(rec_base, hits_repo=None)


def test_daily_cli_rejects_unknown_track() -> None:
    with pytest.raises(SystemExit) as exc:
        daily_main(["--provider", "replay", "--fixtures", "dummy", "--track", "bogus_track"])
    assert exc.value.code == 2
