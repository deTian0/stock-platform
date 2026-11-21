"""Automatic paper ledger for the production ②A board (ADR 0099).

A third book, beside the two that already exist:

* ``local/holdings.json`` is typed by hand and read by ③B.
* ``local/paper_cabin/state.json`` is the manual paper cabin.

This one writes only ``local/paper_auto/``. Each trading day it buys the
production ②A head (``brief["picks"]``) and sells through
:func:`rules.evaluate_exit` — the same function ③B calls — by replaying the
shared loop in :func:`book_replay.replay_book`. Fills land on the next
session's close (``fill_lag_days=1``): the warehouse has no open, and that is
the stricter timing available. Costs go through :class:`portfolio.CostModel`;
the manual broker's zero-fee default is not reused.

Two arms are kept, and only here: the factory exit, and ``trail_tp`` (peak
≥ +8 % then a 5 % give-back). The second arm does not read
``STOCK_PLATFORM_LVREV_TRAIL_TP`` and never changes the factory default.

SIMULATE only. ``liveTradingEnabled=False``. Not investment advice.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from .book_replay import ReplayParams, replay_book
from .picks_backtest import picks_schedule
from .portfolio import CostModel
from .rules import ExitPolicy

ENV_PAPER_AUTO_DIR = "STOCK_PLATFORM_PAPER_AUTO_DIR"

#: Small-account capital (ADR 0098). Imported lazily so this module does not
#: pull the execution package in at import time for callers that only read.
PAPER_AUTO_CAPITAL = 20_000.0

#: Basenames this ledger must never write. The hand book and the manual cabin
#: stay untouched no matter where the directory is pointed.
_FORBIDDEN_NAMES = frozenset({"holdings.json", "state.json"})

ARM_FACTORY = "factory"
ARM_TRAIL_TP = "trail_tp"
ARMS = (ARM_FACTORY, ARM_TRAIL_TP)

#: Bars loaded before the first pick so ``ma60`` exists on the book's first
#: session. The replay window itself still starts on that session.
WARMUP_SESSIONS = 60


def warmup_start(asof: str, sessions: int = WARMUP_SESSIONS) -> str:
    """Return the trading day ``sessions`` before ``asof``.

    ``ma60`` is a 60-session mean, so a book whose bars start on the first
    pick cannot see a trend break until the 60th day. Loading this far back
    fills the average; the caller still slices the replay to the first pick,
    so ``held_days`` does not count the warmup.
    """
    from datetime import date

    from stock_platform_providers.calendar import get_trading_calendar

    cursor = date.fromisoformat(str(asof)[:10])
    cal = get_trading_calendar("CN")
    for _ in range(int(sessions)):
        cursor = cal.prev_trading_day(cursor)
    return cursor.isoformat()


def default_paper_auto_dir() -> Path:
    raw = (os.environ.get(ENV_PAPER_AUTO_DIR) or "").strip()
    if raw:
        return Path(raw)
    return Path.cwd() / "local" / "paper_auto"


def _guard(path: Path, root: Path) -> Path:
    if path.name.lower() in _FORBIDDEN_NAMES:
        raise ValueError(f"自动模拟账拒绝写入生产账本文件名: {path.name}")
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"自动模拟账路径必须位于 {root} 下，拒绝: {path}") from exc
    return path


def _arm_policy(arm: str) -> ExitPolicy:
    if arm == ARM_FACTORY:
        return ExitPolicy()
    if arm == ARM_TRAIL_TP:
        return ExitPolicy(trail_tp=True)
    raise ValueError(f"unknown paper-auto arm: {arm!r}")


def _provider_for(schedule: Mapping[str, list[dict[str, Any]]]):
    """Entry provider that offers only the production ②A picks of that day.

    The close and ``pct_chg`` come from the feature frame, not the brief, so a
    stale pick price can never be traded. A code absent from the frame is
    skipped — there is no bar to fill against.
    """

    def _provider(ctx):
        wanted = {row["code"] for row in schedule.get(ctx.day, [])}
        if not wanted:
            return []
        frame = ctx.frame
        out: list[dict[str, Any]] = []
        for _, row in frame.iterrows():
            code = str(row["code"])
            if code not in wanted:
                continue
            out.append(
                {
                    "code": code,
                    "close": float(row["close"]),
                    "pct_chg": row.get("pct_chg"),
                }
            )
        return out

    return _provider


def replay_arm(
    feats,
    picks: Sequence[Mapping[str, Any]],
    *,
    arm: str,
    capital: float = PAPER_AUTO_CAPITAL,
) -> dict[str, Any]:
    """Replay one arm of the automatic book over an already-built feature frame.

    Always from the first bar, never resumed from a saved book: ``held_days``
    counts sessions inside the frame, so restarting midway would let an old
    position exit on the wrong day. The caller keeps it cheap by loading bars
    only for the codes the pick ledger ever named.
    """
    params = ReplayParams(
        initial_capital=float(capital),
        cost_model=CostModel(),
        exit_policy=_arm_policy(arm),
        fill_lag_days=1,
    )
    result = replay_book(feats, entry_provider=_provider_for(picks_schedule(picks)), params=params)
    result["arm"] = arm
    result["fillLagDays"] = 1
    result["capital"] = float(capital)
    return result


def run_paper_auto(
    feats,
    picks: Sequence[Mapping[str, Any]],
    *,
    capital: float = PAPER_AUTO_CAPITAL,
    out_dir: Path | str | None = None,
    asof: str | None = None,
) -> dict[str, Any]:
    """Replay both arms and, when ``out_dir`` is given, persist the book.

    Writes ``book.json`` (latest state of both arms) and appends one row per
    arm to ``equity.jsonl``. Re-running the same ``asof`` replaces that day's
    rows instead of duplicating them.
    """
    arms = {
        arm: replay_arm(feats, picks, arm=arm, capital=capital) for arm in ARMS
    }
    payload: dict[str, Any] = {
        "ok": True,
        "asof": asof,
        "capital": float(capital),
        "fillLagDays": 1,
        "source": "production-2a",
        "environment": "SIMULATE",
        "liveTradingEnabled": False,
        "disclaimer": "自动模拟账（研究口径）；只买生产榜 ②A；下一交易日收盘成交；非投资建议。",
        "arms": {
            arm: {
                "finalEquity": result["final_equity"],
                "cash": result["cash"],
                "nDays": result["n_days"],
                "openPositions": result["open_positions"],
                "nTrades": len(result["trades"]),
                "lastEquity": (result["equity_curve"] or [None])[-1],
            }
            for arm, result in arms.items()
        },
    }
    if out_dir is not None:
        root = Path(out_dir)
        root.mkdir(parents=True, exist_ok=True)
        book_path = _guard(root / "book.json", root)
        equity_path = _guard(root / "equity.jsonl", root)
        book_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        _append_equity(equity_path, payload)
        payload["bookPath"] = str(book_path)
        payload["equityPath"] = str(equity_path)
    return payload


def _append_equity(path: Path, payload: Mapping[str, Any]) -> None:
    """Append one JSONL row per arm, dropping any earlier row for the same day."""
    asof = str(payload.get("asof") or "")
    kept: list[str] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                kept.append(line)
                continue
            if asof and str(row.get("asof") or "") == asof:
                continue
            kept.append(line)
    for arm, summary in (payload.get("arms") or {}).items():
        last = summary.get("lastEquity") or {}
        kept.append(
            json.dumps(
                {
                    "asof": asof,
                    "arm": arm,
                    "date": last.get("date"),
                    "equity": last.get("equity"),
                    "nPositions": last.get("n_positions"),
                    "finalEquity": summary.get("finalEquity"),
                },
                ensure_ascii=False,
            )
        )
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def settle_paper_auto(
    *,
    briefs: Sequence[Mapping[str, Any]],
    feats,
    out_dir: Path | str | None = None,
    asof: str | None = None,
    capital: float = PAPER_AUTO_CAPITAL,
) -> dict[str, Any]:
    """Build the ②A pick list from brief payloads and replay both arms.

    ``briefs`` are full brief documents. Only ``brief["picks"]`` is read, so a
    secondary selection or a shadow board carried in the same document cannot
    enter the book.
    """
    from .picks_backtest import picks_from_brief

    picks: list[dict[str, Any]] = []
    for brief in briefs:
        picks.extend(picks_from_brief(brief))
    root = Path(out_dir) if out_dir is not None else default_paper_auto_dir()
    payload = run_paper_auto(feats, picks, capital=capital, out_dir=root, asof=asof)
    payload["nPicks"] = len(picks)
    return payload


__all__ = [
    "ARM_FACTORY",
    "ARM_TRAIL_TP",
    "ARMS",
    "ENV_PAPER_AUTO_DIR",
    "PAPER_AUTO_CAPITAL",
    "WARMUP_SESSIONS",
    "default_paper_auto_dir",
    "warmup_start",
    "replay_arm",
    "run_paper_auto",
    "settle_paper_auto",
]
