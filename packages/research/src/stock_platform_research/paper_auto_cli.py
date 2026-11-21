"""CLI ``stock-platform-paper-auto`` — daily automatic paper book (ADR 0099).

Reads the production ②A head out of the briefs tree, replays both arms through
the shared book loop and writes ``local/paper_auto/``. Read-only on the market
warehouse; never touches ``local/holdings.json`` or the manual paper cabin.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .backtest import prepare_book_frame
from .backtest_cli import ENV_DB, load_engine_bars
from .dotenv import load_dotenv
from .paper_auto import default_paper_auto_dir, settle_paper_auto, warmup_start
from .picks_backtest import picks_from_brief


def load_briefs(briefs_dir: str | Path) -> list[dict]:
    """Every readable ``{asof}/brief.json`` under ``briefs_dir``, oldest first."""
    root = Path(briefs_dir)
    out: list[dict] = []
    for path in sorted(root.glob("*/brief.json")):
        try:
            brief = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(brief, dict):
            out.append(brief)
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="stock-platform-paper-auto",
        description="Replay the production ②A board as an automatic paper book (SIMULATE).",
    )
    p.add_argument("--db", default="", help=f"market.db path (default: ${ENV_DB})")
    p.add_argument("--briefs-dir", required=True, help="briefs/ tree holding {asof}/brief.json")
    p.add_argument("--out", default=None, help="ledger dir (default local/paper_auto)")
    p.add_argument("--asof", default=None, help="session being settled, YYYY-MM-DD")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    import os

    db = args.db or os.environ.get(ENV_DB, "")
    if not db:
        print(f"[fail] 未给行情库（--db 或 ${ENV_DB}）", file=sys.stderr)
        return 1

    briefs = load_briefs(args.briefs_dir)
    picks = [row for brief in briefs for row in picks_from_brief(brief)]
    codes = sorted({row["code"] for row in picks})
    if not codes:
        print("[skip] 简报里没有生产榜 ②A，自动模拟账不建仓")
        return 0

    start = min(row["date"] for row in picks)
    end = args.asof or date.today().isoformat()
    # Warmup is for ma60 only. prepare_book_frame slices ``start`` after the
    # rolling features, so the replay still begins on the first pick.
    bars = load_engine_bars(db, start=warmup_start(start), end=end, codes=codes)
    if bars.empty:
        print("[skip] 行情库没有这些代码的日线，自动模拟账跳过")
        return 0
    feats = prepare_book_frame(bars, universe="all", start=start, end=end)

    payload = settle_paper_auto(
        briefs=briefs,
        feats=feats,
        out_dir=args.out or default_paper_auto_dir(),
        asof=end,
    )
    summary = {
        "ok": payload["ok"],
        "asof": payload["asof"],
        "nPicks": payload["nPicks"],
        "bookPath": payload.get("bookPath"),
        "arms": {
            arm: {"finalEquity": s["finalEquity"], "nTrades": s["nTrades"]}
            for arm, s in payload["arms"].items()
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
