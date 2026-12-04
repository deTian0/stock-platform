"""Forward-evidence review — pre-registered thresholds, read-only (M49).

Four ledgers are judged against thresholds fixed **before** looking at live
results (Y1 spirit / ADR 0077). Sample below ``MIN_MEANINGFUL_SAMPLE`` always
yields ``insufficient`` — never a directional pass/fail.

This module **never writes** any ledger, never changes factory defaults, and
never treats a missing benchmark as zero excess.

SIMULATE only. Not investment advice.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .benchmark import DEFAULT_BENCHMARK_SYMBOL, resolve_benchmark_symbol
from .paper_auto import ARMS, PAPER_AUTO_CAPITAL, default_paper_auto_dir
from .performance import MIN_MEANINGFUL_SAMPLE, load_jsonl
from .portfolio import compute_metrics
from .shadow_board.performance import shadow_performance_summary

VERDICT_INSUFFICIENT = "insufficient"
VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_WATCH = "watch"
VERDICT_REFERENCE = "reference_only"

PROTOCOL_VERSION = "2026-12-04"
FIRST_REVIEW_DATE = "2026-12-08"
REVIEW_CADENCE = "every 20 additional settled samples or monthly, whichever later"

# Reserved forward path for tracks (no writer in M49; absence ⇒ insufficient).
ENV_TRACKS_DIR = "STOCK_PLATFORM_TRACKS_DIR"
DEFAULT_TRACK_IDS = ("baseline", "attack", "defense")


@dataclass(frozen=True)
class ForwardRule:
    """Pre-registered absolute + relative thresholds.

    Absolute floors cite Y1 ``AdoptionRule`` margins and the factory in-sample
    envelope (ADR 0100 evidence is **in-sample only** — used here as a ceiling
    reference for drawdown/turnover, never as a pass claim).
    """

    min_sample: int = MIN_MEANINGFUL_SAMPLE
    # Portfolio-style absolute floors
    min_sharpe: float = 0.05  # same magnitude as Y1 min_sharpe_margin above 0
    max_drawdown_floor: float = -0.25  # must be ≥ this (baseline in-sample ≈ −0.21)
    min_win_rate: float = 0.40
    max_turnover_per_year: float = 150.0  # attack in-sample ≈ 119; ceiling not a target
    min_total_return: float = 0.0
    # Decision-ledger (shadow Set A) absolute
    min_avg_return: float = 0.0
    min_up_rate: float = 0.40
    fail_avg_return: float = -0.02
    fail_up_rate: float = 0.35
    # Relative margins — copied from Y1 AdoptionRule (ADR 0077)
    min_sharpe_margin: float = 0.05
    max_drawdown_tolerance: float = 0.05
    max_winrate_drop: float = 0.05


DEFAULT_FORWARD_RULE = ForwardRule()


@dataclass(frozen=True)
class LedgerSpec:
    ledger_id: str
    label: str
    start_date: str
    capital: float | None
    fill_lag_days: int | None
    costed: bool
    role: str  # "primary" | "relative" | "reference"
    notes: str = ""


LEDGER_SPECS: tuple[LedgerSpec, ...] = (
    LedgerSpec(
        ledger_id="shadow_set_a",
        label="影子终榜 Set A（硬仲裁）",
        start_date="2026-11-04",
        capital=None,
        fill_lag_days=None,
        costed=False,
        role="primary",
        notes="持有窗口复用主绩效 5d；与 recommend_decisions 物理隔离；费用未扣。",
    ),
    LedgerSpec(
        ledger_id="shadow_set_b",
        label="影子终榜 Set B（顾问排序）",
        start_date="2026-11-04",
        capital=None,
        fill_lag_days=None,
        costed=False,
        role="primary",
        notes="只评顾问排序/胜率是否含信息；无顾问字段时 available=false。",
    ),
    LedgerSpec(
        ledger_id="paper_auto_factory",
        label="自动模拟账 · 现行出场",
        start_date="2026-11-21",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=1,
        costed=True,
        role="primary",
        notes="生产榜 ②A；CostModel；下一交易日收盘；本金 2 万（ADR 0098/0099）。",
    ),
    LedgerSpec(
        ledger_id="paper_auto_trail_tp",
        label="自动模拟账 · trail_tp 臂",
        start_date="2026-11-21",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=1,
        costed=True,
        role="relative",
        notes="相对 factory 臂用 Y1 边际；不读 STOCK_PLATFORM_LVREV_TRAIL_TP。",
    ),
    LedgerSpec(
        ledger_id="track_baseline",
        label="tracks · baseline",
        start_date="2026-12-04",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=1,
        costed=True,
        role="primary",
        notes="前向账本路径预留 local/tracks/baseline/；缺文件 ⇒ insufficient。",
    ),
    LedgerSpec(
        ledger_id="track_attack",
        label="tracks · attack",
        start_date="2026-12-04",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=1,
        costed=True,
        role="relative",
        notes="相对 baseline 用 Y1 边际；样本内回测数字不得当作前向证据。",
    ),
    LedgerSpec(
        ledger_id="track_defense",
        label="tracks · defense",
        start_date="2026-12-04",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=1,
        costed=True,
        role="relative",
        notes="相对 baseline 用 Y1 边际；需 momentum 列。",
    ),
    LedgerSpec(
        ledger_id="paper_cabin",
        label="手工模拟舱",
        start_date="2026-11-08",
        capital=PAPER_AUTO_CAPITAL,
        fill_lag_days=None,
        costed=False,
        role="reference",
        notes="仅参考，永不作为采纳依据；命令驱动，非日循环自动账。",
    ),
)


def default_tracks_dir() -> Path:
    import os

    raw = (os.environ.get(ENV_TRACKS_DIR) or "").strip()
    if raw:
        return Path(raw)
    return Path.cwd() / "local" / "tracks"


def default_paper_cabin_path() -> Path:
    return Path.cwd() / "local" / "paper_cabin" / "state.json"


def _gap(value: float | None, threshold: float | None, *, higher_is_better: bool) -> float | None:
    if value is None or threshold is None:
        return None
    return (value - threshold) if higher_is_better else (threshold - value)


def _sample_verdict(sample_size: int, rule: ForwardRule) -> str | None:
    """Return ``insufficient`` when below floor; else ``None`` (caller continues)."""
    if sample_size < int(rule.min_sample):
        return VERDICT_INSUFFICIENT
    return None


def evaluate_decision_ledger(
    *,
    ledger_id: str,
    label: str,
    sample_size: int,
    metrics: Mapping[str, Any],
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
    benchmark_available: bool | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Absolute gates for shadow-style decision metrics (avg_return / up_rate).

    Missing benchmark ⇒ excess fields stay unavailable; never coerced to 0.
    Sample below floor ⇒ ``insufficient`` with no directional reading.
    """
    min_s = int(rule.min_sample)
    distance = {
        "sample": sample_size - min_s,
        "avg_return_to_pass": _gap(metrics.get("avg_return"), rule.min_avg_return, higher_is_better=True),
        "up_rate_to_pass": _gap(metrics.get("up_rate"), rule.min_up_rate, higher_is_better=True),
    }
    base: dict[str, Any] = {
        "ledgerId": ledger_id,
        "label": label,
        "sampleSize": sample_size,
        "minSample": min_s,
        "sampleSufficient": sample_size >= min_s,
        "metrics": dict(metrics),
        "thresholds": {
            "min_avg_return": rule.min_avg_return,
            "min_up_rate": rule.min_up_rate,
            "fail_avg_return": rule.fail_avg_return,
            "fail_up_rate": rule.fail_up_rate,
        },
        "distanceToThreshold": distance,
        "benchmarkAvailable": benchmark_available,
        "blockingChecks": [],
        "reasons": [],
    }
    if extra:
        base.update(dict(extra))

    early = _sample_verdict(sample_size, rule)
    if early:
        base["verdict"] = early
        base["reasons"] = [
            f"样本不足（{sample_size} < {min_s}），不做方向性结论"
        ]
        return base

    avg_ret = metrics.get("avg_return")
    up_rate = metrics.get("up_rate")
    blocking: list[str] = []
    fail_hits = 0
    pass_hits = 0

    if avg_ret is None:
        blocking.append("avg_return_missing")
    else:
        if avg_ret <= rule.fail_avg_return:
            fail_hits += 1
            blocking.append("avg_return_fail")
        elif avg_ret >= rule.min_avg_return:
            pass_hits += 1
        else:
            blocking.append("avg_return_watch")

    if up_rate is None:
        blocking.append("up_rate_missing")
    else:
        if up_rate < rule.fail_up_rate:
            fail_hits += 1
            blocking.append("up_rate_fail")
        elif up_rate >= rule.min_up_rate:
            pass_hits += 1
        else:
            blocking.append("up_rate_watch")

    if fail_hits > 0:
        verdict = VERDICT_FAIL
        reasons = ["触及失败阈值：" + ",".join(blocking)]
    elif pass_hits >= 2 and not any(b.endswith("_missing") for b in blocking):
        verdict = VERDICT_PASS
        reasons = ["样本充足且绝对闸门全过"]
    else:
        verdict = VERDICT_WATCH
        reasons = ["样本充足但未同时满足通过/失败阈值，继续观察"]

    if benchmark_available is False:
        reasons.append("基准不可用：超额字段标 unavailable，不按 0 计")

    base["verdict"] = verdict
    base["blockingChecks"] = blocking
    base["reasons"] = reasons
    return base


def evaluate_portfolio_ledger(
    *,
    ledger_id: str,
    label: str,
    sample_size: int,
    metrics: Mapping[str, Any],
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
    baseline_metrics: Mapping[str, Any] | None = None,
    role: str = "primary",
    benchmark_available: bool | None = None,
    excess_return: float | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Absolute (+ optional relative-to-baseline) gates for equity-curve ledgers."""
    min_s = int(rule.min_sample)
    distance = {
        "sample": sample_size - min_s,
        "sharpe_to_pass": _gap(metrics.get("sharpe"), rule.min_sharpe, higher_is_better=True),
        "drawdown_to_floor": _gap(
            metrics.get("max_drawdown"), rule.max_drawdown_floor, higher_is_better=True
        ),
        "win_rate_to_pass": _gap(metrics.get("win_rate"), rule.min_win_rate, higher_is_better=True),
        "turnover_to_ceiling": _gap(
            metrics.get("turnover_per_year"),
            rule.max_turnover_per_year,
            higher_is_better=False,
        ),
        "total_return_to_pass": _gap(
            metrics.get("total_return"), rule.min_total_return, higher_is_better=True
        ),
    }
    base: dict[str, Any] = {
        "ledgerId": ledger_id,
        "label": label,
        "role": role,
        "sampleSize": sample_size,
        "minSample": min_s,
        "sampleSufficient": sample_size >= min_s,
        "metrics": dict(metrics),
        "thresholds": {
            "min_sharpe": rule.min_sharpe,
            "max_drawdown_floor": rule.max_drawdown_floor,
            "min_win_rate": rule.min_win_rate,
            "max_turnover_per_year": rule.max_turnover_per_year,
            "min_total_return": rule.min_total_return,
            "min_sharpe_margin": rule.min_sharpe_margin,
            "max_drawdown_tolerance": rule.max_drawdown_tolerance,
            "max_winrate_drop": rule.max_winrate_drop,
        },
        "distanceToThreshold": distance,
        "benchmarkAvailable": benchmark_available,
        "excessReturn": excess_return,
        "blockingChecks": [],
        "reasons": [],
    }
    if extra:
        base.update(dict(extra))

    early = _sample_verdict(sample_size, rule)
    if early:
        base["verdict"] = early
        base["reasons"] = [f"样本不足（{sample_size} < {min_s}），不做方向性结论"]
        return base

    blocking: list[str] = []
    fail = False
    absolute_pass = True

    sharpe = metrics.get("sharpe")
    mdd = metrics.get("max_drawdown")
    win_rate = metrics.get("win_rate")
    turnover = metrics.get("turnover_per_year")
    total_return = metrics.get("total_return")

    def _need(name: str, value: Any) -> bool:
        if value is None:
            blocking.append(f"{name}_missing")
            return False
        return True

    if _need("sharpe", sharpe):
        if float(sharpe) < rule.min_sharpe:
            absolute_pass = False
            if float(sharpe) < 0:
                fail = True
                blocking.append("sharpe_fail")
            else:
                blocking.append("sharpe_watch")
    else:
        absolute_pass = False

    if _need("max_drawdown", mdd):
        if float(mdd) < rule.max_drawdown_floor:
            fail = True
            absolute_pass = False
            blocking.append("drawdown_fail")
    else:
        absolute_pass = False

    if win_rate is not None:
        if float(win_rate) < rule.min_win_rate:
            absolute_pass = False
            if float(win_rate) < rule.fail_up_rate:
                fail = True
                blocking.append("win_rate_fail")
            else:
                blocking.append("win_rate_watch")
    # win_rate may be missing when trade log absent — do not invent; block pass
    else:
        absolute_pass = False
        blocking.append("win_rate_missing")

    if turnover is not None and float(turnover) > rule.max_turnover_per_year:
        absolute_pass = False
        blocking.append("turnover_watch")

    if _need("total_return", total_return):
        if float(total_return) < rule.min_total_return:
            absolute_pass = False
            if float(total_return) < rule.fail_avg_return:
                fail = True
                blocking.append("total_return_fail")
            else:
                blocking.append("total_return_watch")
    else:
        absolute_pass = False

    # Relative arm vs baseline (Y1 margins) when provided
    relative_pass: bool | None = None
    if role == "relative" and baseline_metrics is not None:
        relative_pass = True
        b_sharpe = baseline_metrics.get("sharpe")
        b_mdd = baseline_metrics.get("max_drawdown")
        b_wr = baseline_metrics.get("win_rate")
        if sharpe is None or b_sharpe is None:
            relative_pass = False
            blocking.append("relative_sharpe_missing")
        elif float(sharpe) - float(b_sharpe) < rule.min_sharpe_margin:
            relative_pass = False
            blocking.append("relative_sharpe_margin")
        if mdd is None or b_mdd is None:
            relative_pass = False
            blocking.append("relative_drawdown_missing")
        elif float(mdd) < float(b_mdd) - rule.max_drawdown_tolerance:
            relative_pass = False
            fail = True
            blocking.append("relative_drawdown_fail")
        if win_rate is not None and b_wr is not None:
            if float(win_rate) - float(b_wr) < -rule.max_winrate_drop:
                relative_pass = False
                blocking.append("relative_winrate_drop")
        base["baselineMetrics"] = dict(baseline_metrics)
        base["relativePass"] = relative_pass

    if benchmark_available is False:
        base["excessReturn"] = None
        blocking.append("benchmark_unavailable")

    if fail:
        verdict = VERDICT_FAIL
        reasons = ["触及失败阈值：" + ",".join(blocking)]
    elif absolute_pass and (relative_pass is None or relative_pass):
        verdict = VERDICT_PASS
        reasons = ["样本充足且绝对" + ("+相对" if relative_pass is not None else "") + "闸门全过"]
    else:
        verdict = VERDICT_WATCH
        reasons = ["样本充足但未同时满足通过/失败阈值，继续观察"]

    if benchmark_available is False:
        reasons.append("基准不可用：超额标 unavailable，不按 0 计")

    base["verdict"] = verdict
    base["blockingChecks"] = blocking
    base["reasons"] = reasons
    return base


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _equity_metrics_from_snapshots(
    rows: Sequence[Mapping[str, Any]],
    *,
    capital: float,
    n_trades: int | None = None,
) -> tuple[int, dict[str, Any]]:
    """Build portfolio metrics from sparse asof equity snapshots.

    ``sample_size`` = number of distinct asof points (forward observation days).
    """
    points = []
    for row in rows:
        eq = row.get("equity")
        if eq is None:
            eq = row.get("finalEquity")
        day = str(row.get("date") or row.get("asof") or "")[:10]
        if eq is None or not day:
            continue
        try:
            points.append({"date": day, "equity": float(eq)})
        except (TypeError, ValueError):
            continue
    # stable unique by date (last wins)
    by_day: dict[str, dict[str, Any]] = {}
    for p in points:
        by_day[p["date"]] = p
    curve = [by_day[d] for d in sorted(by_day)]
    sample = len(curve)
    trades: list[dict[str, Any]] = []
    if n_trades:
        # Placeholder trade rows so compute_metrics can expose n_trades; win_rate
        # stays 0.0 with empty net_ret — callers should prefer book.json win stats
        # when available. We pass n_trades via override below.
        trades = [{"net_ret": 0.0} for _ in range(int(n_trades))]
    metrics = compute_metrics(curve, trades, initial_capital=float(capital))
    if n_trades is not None:
        metrics = dict(metrics)
        metrics["n_trades"] = int(n_trades)
        # Without per-trade net_ret, win_rate is not meaningful — mark missing.
        metrics["win_rate"] = None
    if sample == 0:
        return 0, {
            "n_days": 0,
            "total_return": None,
            "max_drawdown": None,
            "sharpe": None,
            "win_rate": None,
            "turnover_per_year": None,
            "n_trades": int(n_trades or 0),
        }
    return sample, metrics


def review_shadow(
    *,
    shadow_dir: Path | str | None = None,
    path: Path | str | None = None,
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
) -> list[dict[str, Any]]:
    summary = shadow_performance_summary(path=path, shadow_dir=shadow_dir)
    set_a = (summary.get("setA") or {}).get("metrics") or {}
    settled = int(summary.get("settledCount") or set_a.get("count") or 0)
    # Alpha / outperform present ⇒ benchmark contributed; None ⇒ unavailable.
    bench_ok: bool | None
    if set_a.get("avg_alpha") is not None or set_a.get("outperform_rate") is not None:
        bench_ok = True
    elif settled > 0:
        bench_ok = False
    else:
        bench_ok = None

    row_a = evaluate_decision_ledger(
        ledger_id="shadow_set_a",
        label="影子终榜 Set A（硬仲裁）",
        sample_size=settled,
        metrics={
            "avg_return": set_a.get("avg_return"),
            "up_rate": set_a.get("up_rate"),
            "avg_alpha": set_a.get("avg_alpha"),
            "outperform_rate": set_a.get("outperform_rate"),
            "direction_accuracy": set_a.get("direction_accuracy"),
            "count": settled,
        },
        rule=rule,
        benchmark_available=bench_ok,
        extra={
            "startDate": "2026-11-04",
            "decisionDays": summary.get("decisionDays"),
            "pendingCount": summary.get("pendingCount"),
            "logPath": summary.get("logPath"),
        },
    )

    set_b = summary.get("setB") or {}
    b_available = bool(set_b.get("available"))
    b_samples = int(set_b.get("topHalfCount") or 0) + (
        int(set_b.get("winRateSamples") or 0)
    )
    # Set B uses advisory spread; no directional conclusion without availability.
    if not b_available:
        row_b: dict[str, Any] = {
            "ledgerId": "shadow_set_b",
            "label": "影子终榜 Set B（顾问排序）",
            "sampleSize": 0,
            "minSample": int(rule.min_sample),
            "sampleSufficient": False,
            "verdict": VERDICT_INSUFFICIENT,
            "metrics": dict(set_b),
            "benchmarkAvailable": None,
            "blockingChecks": ["advisory_unavailable"],
            "reasons": ["顾问字段不可用（available=false），不做方向性结论"],
            "distanceToThreshold": {"sample": -int(rule.min_sample)},
            "startDate": "2026-11-04",
        }
    else:
        spread = set_b.get("topMinusBottom")
        row_b = evaluate_decision_ledger(
            ledger_id="shadow_set_b",
            label="影子终榜 Set B（顾问排序）",
            sample_size=max(b_samples, int(set_b.get("rankedDays") or 0)),
            metrics={
                "avg_return": spread,
                "up_rate": None,
                "topMinusBottom": spread,
                "brierScore": set_b.get("brierScore"),
            },
            rule=rule,
            benchmark_available=None,
            extra={"startDate": "2026-11-04", "setB": dict(set_b)},
        )
        # Override: Set B pass if spread > 0 when sample enough; fail if spread < fail floor.
        if row_b["verdict"] != VERDICT_INSUFFICIENT and spread is not None:
            if float(spread) <= rule.fail_avg_return:
                row_b["verdict"] = VERDICT_FAIL
                row_b["reasons"] = ["顾问排序 top−bottom 触及失败阈值"]
            elif float(spread) > rule.min_avg_return:
                row_b["verdict"] = VERDICT_PASS
                row_b["reasons"] = ["顾问排序 top−bottom 为正且样本充足"]
            else:
                row_b["verdict"] = VERDICT_WATCH
                row_b["reasons"] = ["顾问排序样本充足但利差未过通过线，继续观察"]

    return [row_a, row_b]


def review_paper_auto(
    *,
    out_dir: Path | str | None = None,
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
    benchmark_available: bool | None = None,
) -> list[dict[str, Any]]:
    root = Path(out_dir) if out_dir is not None else default_paper_auto_dir()
    book = _load_json(root / "book.json") or {}
    equity_rows = load_jsonl(root / "equity.jsonl")
    capital = float(book.get("capital") or PAPER_AUTO_CAPITAL)
    arms_book = book.get("arms") or {}

    # Factory first so trail_tp can compare.
    factory_metrics: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []

    for arm in ARMS:
        rows = [r for r in equity_rows if str(r.get("arm") or "") == arm]
        n_trades = None
        if isinstance(arms_book.get(arm), Mapping):
            n_trades = arms_book[arm].get("nTrades")
            try:
                n_trades = int(n_trades) if n_trades is not None else None
            except (TypeError, ValueError):
                n_trades = None
        sample, metrics = _equity_metrics_from_snapshots(
            rows, capital=capital, n_trades=n_trades
        )
        # Prefer observation-day count; if equity.jsonl sparse but book has nDays,
        # still require min_sample on forward asof points (not replay length).
        ledger_id = f"paper_auto_{arm}"
        label = "自动模拟账 · 现行出场" if arm == "factory" else "自动模拟账 · trail_tp 臂"
        role = "primary" if arm == "factory" else "relative"
        baseline = factory_metrics if role == "relative" else None
        row = evaluate_portfolio_ledger(
            ledger_id=ledger_id,
            label=label,
            sample_size=sample,
            metrics=metrics,
            rule=rule,
            baseline_metrics=baseline,
            role=role,
            benchmark_available=benchmark_available,
            extra={
                "startDate": "2026-11-21",
                "capital": capital,
                "fillLagDays": 1,
                "costed": True,
                "bookPath": str(root / "book.json"),
                "arm": arm,
            },
        )
        if arm == "factory":
            factory_metrics = metrics
        results.append(row)
    return results


def review_tracks(
    *,
    tracks_dir: Path | str | None = None,
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
    benchmark_available: bool | None = None,
) -> list[dict[str, Any]]:
    root = Path(tracks_dir) if tracks_dir is not None else default_tracks_dir()
    baseline_metrics: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    for track_id in DEFAULT_TRACK_IDS:
        arm_dir = root / track_id
        book = _load_json(arm_dir / "book.json") or {}
        equity_rows = load_jsonl(arm_dir / "equity.jsonl") if arm_dir.is_dir() else []
        capital = float(book.get("capital") or PAPER_AUTO_CAPITAL)
        n_trades = None
        arms = book.get("arms") or book
        # Accept either {"finalEquity", "nTrades"} at top level or nested.
        if "nTrades" in book:
            try:
                n_trades = int(book["nTrades"])
            except (TypeError, ValueError):
                n_trades = None
        sample, metrics = _equity_metrics_from_snapshots(
            equity_rows, capital=capital, n_trades=n_trades
        )
        role = "primary" if track_id == "baseline" else "relative"
        row = evaluate_portfolio_ledger(
            ledger_id=f"track_{track_id}",
            label=f"tracks · {track_id}",
            sample_size=sample,
            metrics=metrics,
            rule=rule,
            baseline_metrics=baseline_metrics if role == "relative" else None,
            role=role,
            benchmark_available=benchmark_available,
            extra={
                "startDate": "2026-12-04",
                "capital": capital,
                "fillLagDays": 1,
                "costed": True,
                "tracksDir": str(arm_dir),
                "ledgerPresent": bool(equity_rows) or bool(book),
            },
        )
        if track_id == "baseline":
            baseline_metrics = metrics
        if not equity_rows and not book:
            row["verdict"] = VERDICT_INSUFFICIENT
            row["reasons"] = [
                f"未找到前向账本（预留路径 {arm_dir}/equity.jsonl）；不做方向性结论"
            ]
            row["blockingChecks"] = ["ledger_missing"]
            row["sampleSufficient"] = False
        results.append(row)
    return results


def review_paper_cabin(
    *,
    state_path: Path | str | None = None,
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
) -> dict[str, Any]:
    path = Path(state_path) if state_path is not None else default_paper_cabin_path()
    state = _load_json(path)
    if not state:
        return {
            "ledgerId": "paper_cabin",
            "label": "手工模拟舱",
            "role": "reference",
            "sampleSize": 0,
            "minSample": int(rule.min_sample),
            "sampleSufficient": False,
            "verdict": VERDICT_REFERENCE,
            "metrics": {},
            "reasons": ["无 state.json；仅参考，永不作为采纳依据"],
            "blockingChecks": ["ledger_missing"],
            "distanceToThreshold": {"sample": -int(rule.min_sample)},
            "startDate": "2026-11-08",
            "statePath": str(path),
        }

    fills = state.get("fills") or state.get("accepted") or []
    if not isinstance(fills, list):
        fills = []
    sample = len(fills)
    cash = state.get("cash")
    try:
        cash_f = float(cash) if cash is not None else None
    except (TypeError, ValueError):
        cash_f = None
    capital = PAPER_AUTO_CAPITAL
    total_return = None
    if cash_f is not None and capital > 0:
        # Rough: cash + mark-to-market positions if present
        positions = state.get("positions") or []
        pos_val = 0.0
        if isinstance(positions, list):
            for p in positions:
                if not isinstance(p, Mapping):
                    continue
                try:
                    qty = float(p.get("qty") or p.get("quantity") or 0)
                    px = float(p.get("last") or p.get("avg_price") or p.get("avgPrice") or 0)
                    pos_val += qty * px
                except (TypeError, ValueError):
                    continue
        total_return = (cash_f + pos_val) / capital - 1.0

    row = {
        "ledgerId": "paper_cabin",
        "label": "手工模拟舱",
        "role": "reference",
        "sampleSize": sample,
        "minSample": int(rule.min_sample),
        "sampleSufficient": sample >= int(rule.min_sample),
        "verdict": VERDICT_REFERENCE,
        "metrics": {"total_return": total_return, "n_fills": sample, "cash": cash_f},
        "reasons": ["仅参考，永不作为采纳 / 改默认的依据"],
        "blockingChecks": [],
        "distanceToThreshold": {"sample": sample - int(rule.min_sample)},
        "startDate": "2026-11-08",
        "statePath": str(path),
    }
    return row


def run_forward_review(
    *,
    shadow_dir: Path | str | None = None,
    paper_auto_dir: Path | str | None = None,
    tracks_dir: Path | str | None = None,
    paper_cabin_path: Path | str | None = None,
    rule: ForwardRule = DEFAULT_FORWARD_RULE,
    benchmark_symbol: str | None = None,
    benchmark_available: bool | None = None,
) -> dict[str, Any]:
    """Read-only review of all four forward ledgers.

    ``benchmark_available=None`` leaves each sub-review to infer; pass ``False``
    to force unavailable (tests / empty aux).
    """
    sym = benchmark_symbol or resolve_benchmark_symbol()
    ledgers: list[dict[str, Any]] = []
    ledgers.extend(review_shadow(shadow_dir=shadow_dir, rule=rule))
    ledgers.extend(
        review_paper_auto(
            out_dir=paper_auto_dir,
            rule=rule,
            benchmark_available=benchmark_available,
        )
    )
    ledgers.extend(
        review_tracks(
            tracks_dir=tracks_dir,
            rule=rule,
            benchmark_available=benchmark_available,
        )
    )
    ledgers.append(review_paper_cabin(state_path=paper_cabin_path, rule=rule))

    counts = {
        VERDICT_INSUFFICIENT: 0,
        VERDICT_PASS: 0,
        VERDICT_FAIL: 0,
        VERDICT_WATCH: 0,
        VERDICT_REFERENCE: 0,
    }
    for row in ledgers:
        v = str(row.get("verdict") or "")
        if v in counts:
            counts[v] += 1

    return {
        "ok": True,
        "protocolVersion": PROTOCOL_VERSION,
        "firstReviewDate": FIRST_REVIEW_DATE,
        "reviewCadence": REVIEW_CADENCE,
        "environment": "SIMULATE",
        "liveTradingEnabled": False,
        "rule": asdict(rule),
        "benchmark": {
            "symbol": sym,
            "defaultSymbol": DEFAULT_BENCHMARK_SYMBOL,
            "available": benchmark_available,
            "note": (
                "基准须经 F1 身份校验（ADR 0090）；不可用时超额标 unavailable，不填 0。"
            ),
        },
        "minMeaningfulSample": int(rule.min_sample),
        "ledgerSpecs": [asdict(s) for s in LEDGER_SPECS],
        "ledgers": ledgers,
        "counts": counts,
        "disclaimer": (
            "前向判定协议只读评审：阈值事前登记；样本不足不做方向性结论；"
            "不改任何出厂默认；非投资建议。"
        ),
    }


def render_forward_review_table(payload: Mapping[str, Any]) -> str:
    """Plain-text table for CLI stdout."""
    lines = [
        f"forward-review protocol={payload.get('protocolVersion')} "
        f"firstReview={payload.get('firstReviewDate')} "
        f"minSample={payload.get('minMeaningfulSample')}",
        f"benchmark={((payload.get('benchmark') or {}).get('symbol'))} "
        f"available={((payload.get('benchmark') or {}).get('available'))}",
        "",
        f"{'ledger':<28} {'sample':>8} {'verdict':<16} reasons",
        "-" * 88,
    ]
    for row in payload.get("ledgers") or []:
        ledger = str(row.get("ledgerId") or "")
        sample = row.get("sampleSize")
        verdict = str(row.get("verdict") or "")
        reason = "; ".join(row.get("reasons") or []) or "—"
        lines.append(f"{ledger:<28} {sample!s:>8} {verdict:<16} {reason}")
    counts = payload.get("counts") or {}
    lines.append("")
    lines.append(
        "counts: "
        + ", ".join(f"{k}={v}" for k, v in counts.items())
    )
    lines.append(str(payload.get("disclaimer") or ""))
    return "\n".join(lines)


__all__ = [
    "DEFAULT_FORWARD_RULE",
    "DEFAULT_TRACK_IDS",
    "ENV_TRACKS_DIR",
    "FIRST_REVIEW_DATE",
    "ForwardRule",
    "LEDGER_SPECS",
    "PROTOCOL_VERSION",
    "REVIEW_CADENCE",
    "VERDICT_FAIL",
    "VERDICT_INSUFFICIENT",
    "VERDICT_PASS",
    "VERDICT_REFERENCE",
    "VERDICT_WATCH",
    "default_paper_cabin_path",
    "default_tracks_dir",
    "evaluate_decision_ledger",
    "evaluate_portfolio_ledger",
    "render_forward_review_table",
    "review_paper_auto",
    "review_paper_cabin",
    "review_shadow",
    "review_tracks",
    "run_forward_review",
]
