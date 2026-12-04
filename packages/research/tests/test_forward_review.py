"""Unit tests for ``forward_review`` (M49) — synthetic fixtures, no network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stock_platform_research.forward_review import (
    DEFAULT_FORWARD_RULE,
    VERDICT_FAIL,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    VERDICT_REFERENCE,
    VERDICT_WATCH,
    ForwardRule,
    evaluate_decision_ledger,
    evaluate_portfolio_ledger,
    render_forward_review_table,
    review_paper_auto,
    review_paper_cabin,
    review_shadow,
    review_tracks,
    run_forward_review,
)
from stock_platform_research.forward_review_cli import main as cli_main
from stock_platform_research.performance import MIN_MEANINGFUL_SAMPLE


def test_min_sample_not_below_platform_floor():
    assert DEFAULT_FORWARD_RULE.min_sample >= MIN_MEANINGFUL_SAMPLE


def test_decision_insufficient_when_sample_low():
    row = evaluate_decision_ledger(
        ledger_id="t",
        label="t",
        sample_size=MIN_MEANINGFUL_SAMPLE - 1,
        metrics={"avg_return": 0.10, "up_rate": 0.80},
    )
    assert row["verdict"] == VERDICT_INSUFFICIENT
    assert row["sampleSufficient"] is False
    assert "不做方向性结论" in row["reasons"][0]


def test_decision_pass_and_fail_boundaries():
    rule = ForwardRule()
    pass_row = evaluate_decision_ledger(
        ledger_id="t",
        label="t",
        sample_size=rule.min_sample,
        metrics={"avg_return": rule.min_avg_return, "up_rate": rule.min_up_rate},
        rule=rule,
    )
    assert pass_row["verdict"] == VERDICT_PASS

    fail_row = evaluate_decision_ledger(
        ledger_id="t",
        label="t",
        sample_size=rule.min_sample,
        metrics={"avg_return": rule.fail_avg_return, "up_rate": rule.fail_up_rate - 0.01},
        rule=rule,
    )
    assert fail_row["verdict"] == VERDICT_FAIL

    watch_row = evaluate_decision_ledger(
        ledger_id="t",
        label="t",
        sample_size=rule.min_sample,
        metrics={
            "avg_return": (rule.fail_avg_return + rule.min_avg_return) / 2.0,
            "up_rate": (rule.fail_up_rate + rule.min_up_rate) / 2.0,
        },
        rule=rule,
    )
    assert watch_row["verdict"] == VERDICT_WATCH


def test_decision_benchmark_unavailable_never_zero():
    row = evaluate_decision_ledger(
        ledger_id="t",
        label="t",
        sample_size=DEFAULT_FORWARD_RULE.min_sample,
        metrics={"avg_return": 0.01, "up_rate": 0.45, "avg_alpha": None},
        benchmark_available=False,
    )
    assert row["benchmarkAvailable"] is False
    assert any("unavailable" in r for r in row["reasons"])
    assert row["metrics"].get("avg_alpha") is None


def test_portfolio_insufficient_and_relative_margin():
    rule = ForwardRule()
    low = evaluate_portfolio_ledger(
        ledger_id="p",
        label="p",
        sample_size=5,
        metrics={"sharpe": 1.0, "max_drawdown": -0.1, "win_rate": 0.5, "total_return": 0.1},
        rule=rule,
    )
    assert low["verdict"] == VERDICT_INSUFFICIENT

    baseline = {
        "sharpe": 0.50,
        "max_drawdown": -0.15,
        "win_rate": 0.45,
        "total_return": 0.10,
        "turnover_per_year": 80.0,
    }
    cand_ok = {
        "sharpe": 0.56,  # +0.06 ≥ 0.05
        "max_drawdown": -0.16,  # within 0.05 of baseline
        "win_rate": 0.44,
        "total_return": 0.12,
        "turnover_per_year": 90.0,
    }
    row = evaluate_portfolio_ledger(
        ledger_id="attack",
        label="attack",
        sample_size=rule.min_sample,
        metrics=cand_ok,
        baseline_metrics=baseline,
        role="relative",
        rule=rule,
    )
    assert row["verdict"] == VERDICT_PASS
    assert row["relativePass"] is True

    cand_bad_dd = dict(cand_ok, max_drawdown=-0.22)  # worse than baseline-0.05
    row_fail = evaluate_portfolio_ledger(
        ledger_id="attack",
        label="attack",
        sample_size=rule.min_sample,
        metrics=cand_bad_dd,
        baseline_metrics=baseline,
        role="relative",
        rule=rule,
    )
    assert row_fail["verdict"] == VERDICT_FAIL
    assert "relative_drawdown_fail" in row_fail["blockingChecks"]


def _write_shadow(tmp: Path, *, settled: int, pending: int = 0, with_alpha: bool = False) -> Path:
    path = tmp / "shadow_decisions.jsonl"
    rows = []
    for i in range(settled):
        rows.append(
            {
                "date": f"2026-11-{(i % 20) + 1:02d}",
                "symbol": f"{600000 + i:06d}",
                "rating": "Buy",
                "raw": "+1.00%" if i % 2 == 0 else "-0.50%",
                "alpha": ("+0.20%" if with_alpha else None),
                "holding": "5d",
                "pending": False,
                "source": "shadow_final_board",
                "school": "S3",
                "setA": {"arbiter": "set_a", "passed": True},
                "setB": {},
            }
        )
    for i in range(pending):
        rows.append(
            {
                "date": "2026-12-01",
                "symbol": f"{601000 + i:06d}",
                "rating": "Buy",
                "raw": None,
                "pending": True,
                "source": "shadow_final_board",
                "setA": {"arbiter": "set_a", "passed": True},
                "setB": {},
            }
        )
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def test_review_shadow_insufficient_on_empty(tmp_path: Path):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    rows = review_shadow(shadow_dir=shadow)
    assert rows[0]["verdict"] == VERDICT_INSUFFICIENT
    assert rows[1]["verdict"] == VERDICT_INSUFFICIENT


def test_review_shadow_benchmark_unavailable(tmp_path: Path):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    _write_shadow(shadow, settled=MIN_MEANINGFUL_SAMPLE, with_alpha=False)
    # place file at default name inside dir
    rows = review_shadow(shadow_dir=shadow)
    assert rows[0]["sampleSize"] == MIN_MEANINGFUL_SAMPLE
    assert rows[0]["benchmarkAvailable"] is False
    assert rows[0]["verdict"] != VERDICT_INSUFFICIENT


def test_review_paper_auto_empty_is_insufficient(tmp_path: Path):
    d = tmp_path / "paper_auto"
    d.mkdir()
    rows = review_paper_auto(out_dir=d)
    assert len(rows) == 2
    assert all(r["verdict"] == VERDICT_INSUFFICIENT for r in rows)


def test_review_tracks_missing_ledger(tmp_path: Path):
    rows = review_tracks(tracks_dir=tmp_path / "tracks")
    assert len(rows) == 3
    assert all(r["verdict"] == VERDICT_INSUFFICIENT for r in rows)
    assert "未找到前向账本" in rows[0]["reasons"][0]


def test_review_paper_cabin_reference_only(tmp_path: Path):
    missing = review_paper_cabin(state_path=tmp_path / "nope.json")
    assert missing["verdict"] == VERDICT_REFERENCE

    state = tmp_path / "state.json"
    state.write_text(
        json.dumps({"cash": 21000.0, "positions": [], "fills": [{"id": 1}] * 5}),
        encoding="utf-8",
    )
    row = review_paper_cabin(state_path=state)
    assert row["verdict"] == VERDICT_REFERENCE
    assert row["sampleSize"] == 5


def test_run_forward_review_empty_local(tmp_path: Path):
    payload = run_forward_review(
        shadow_dir=tmp_path / "shadow",
        paper_auto_dir=tmp_path / "paper_auto",
        tracks_dir=tmp_path / "tracks",
        paper_cabin_path=tmp_path / "cabin" / "state.json",
        benchmark_available=False,
    )
    assert payload["ok"] is True
    assert payload["liveTradingEnabled"] is False
    assert payload["benchmark"]["available"] is False
    table = render_forward_review_table(payload)
    assert "insufficient" in table
    # no primary ledger should pass on empty dirs
    assert payload["counts"][VERDICT_PASS] == 0
    for row in payload["ledgers"]:
        if row["ledgerId"] == "paper_cabin":
            assert row["verdict"] == VERDICT_REFERENCE
        else:
            assert row["verdict"] == VERDICT_INSUFFICIENT


def test_cli_empty_local_exits_zero(tmp_path: Path, capsys):
    code = cli_main(
        [
            "--shadow-dir",
            str(tmp_path / "shadow"),
            "--paper-auto-dir",
            str(tmp_path / "paper_auto"),
            "--tracks-dir",
            str(tmp_path / "tracks"),
            "--paper-cabin",
            str(tmp_path / "cabin" / "state.json"),
            "--benchmark-unavailable",
            "--out",
            str(tmp_path / "out.json"),
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "insufficient" in out
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["counts"]["pass"] == 0
