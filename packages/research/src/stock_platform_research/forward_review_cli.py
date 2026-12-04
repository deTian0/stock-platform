"""CLI ``stock-platform-forward-review`` — read-only forward-evidence review (M49).

Reads the four forward ledgers under ``local/`` (shadow / paper_auto / tracks /
paper_cabin), applies pre-registered thresholds, and prints a table + optional
JSON. Never writes ledgers; never changes factory defaults.

Exit codes: ``0`` report produced · ``1`` bad args.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .dotenv import load_dotenv
from .forward_review import (
    DEFAULT_FORWARD_RULE,
    ForwardRule,
    render_forward_review_table,
    run_forward_review,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="stock-platform-forward-review",
        description="前向判定协议只读评审（样本不足不做方向性结论；SIMULATE）。",
    )
    p.add_argument("--shadow-dir", default=None, help="影子账本目录（默认 local/shadow）")
    p.add_argument(
        "--paper-auto-dir", default=None, help="自动模拟账目录（默认 local/paper_auto）"
    )
    p.add_argument("--tracks-dir", default=None, help="tracks 前向目录（默认 local/tracks）")
    p.add_argument(
        "--paper-cabin", default=None, help="手工模拟舱 state.json（默认 local/paper_cabin/state.json）"
    )
    p.add_argument(
        "--benchmark-unavailable",
        action="store_true",
        help="强制基准不可用（超额标 unavailable，不填 0）",
    )
    p.add_argument(
        "--min-sample",
        type=int,
        default=None,
        help=f"覆盖最小样本（默认 {DEFAULT_FORWARD_RULE.min_sample}，不得用于降低门槛的生产判定）",
    )
    p.add_argument("--json", action="store_true", help="额外打印完整 JSON 到 stdout")
    p.add_argument("--out", default=None, help="可选：把 JSON 报告写入该路径（只写报告，不写账本）")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    rule = DEFAULT_FORWARD_RULE
    if args.min_sample is not None:
        if int(args.min_sample) < 1:
            print("[fail] --min-sample 须 ≥ 1", file=sys.stderr)
            return 1
        rule = ForwardRule(min_sample=int(args.min_sample))

    payload = run_forward_review(
        shadow_dir=args.shadow_dir,
        paper_auto_dir=args.paper_auto_dir,
        tracks_dir=args.tracks_dir,
        paper_cabin_path=args.paper_cabin,
        rule=rule,
        benchmark_available=False if args.benchmark_unavailable else None,
    )
    print(render_forward_review_table(payload))
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[ok] wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
