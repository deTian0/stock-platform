"""③B 操作建议的「具体数量」换算层。

规则层（``rules.evaluate_exit`` / ``evaluate_drift``）是**与仓位无关**的：
它只回答「该不该动」，不回答「动多少股」。这是刻意的——同一套规则要同时服务回测，
而回测自带股本书。代价是 ③B 长期只输出 ``stop_loss(-15.1%)`` 这种**不可执行**的结论。

本模块是**呈现侧的换算步骤**：拿到复核裁决（``position_review.review_positions``）
和账本行（自带 ``qty`` / ``available_qty`` / ``price``），把它翻译成整手取整的委托。

数量只有两个来源，优先级从高到低：

1. ``exit`` 裁决 ⇒ 卖掉**全部可卖**股数（``available_qty``，缺失回退 ``qty``）。
   止损是全有全无的，规则里没有「半仓止损」这回事。
2. ``单票上限``（``cap_weight``）⇒ 若复核后仓位**仍**超过上限，按整手减到上限。
   这是唯一会产生「部分卖出」的地方，且**永不产生 add**。

不实现 ``add``：账本只有一个现金数字、没有组合层面的目标权重，
任何买入数量都只能是拍脑袋，宁可不给。

SIMULATE only. 非投资建议。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

#: 单票权重上限。超上限触发 trim-to-cap（ADR 0081）。
DEFAULT_CAP_WEIGHT = 0.20

#: A 股 / 场内 ETF 的最小交易单位（1 手 = 100 股）。
DEFAULT_LOT = 100


def _f(x: Any) -> float | None:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def _code_of(row: Mapping[str, Any]) -> str:
    for k in ("code", "symbol", "ts_code"):
        if row.get(k) is not None:
            return str(row[k]).strip()
    return ""


def _floor_lot(qty: float, lot: int) -> int:
    if lot <= 1:
        return int(qty)
    return int(math.floor(qty / lot) * lot)


def _ceil_lot(qty: float, lot: int) -> int:
    if lot <= 1:
        return int(math.ceil(qty))
    return int(math.ceil(qty / lot) * lot)


_STALE_REASON = "账过期"


def holdings_book_stale(book_asof: str | None, report_asof: str | None) -> bool:
    """True when the hand book is more than one trading session behind the report.

    A book dated the previous session is the normal case: the operator updates
    it after the close. Two or more sessions behind is the 2026-11-09 failure,
    where an old book produced share counts nobody still held. A missing date
    on either side is **not** stale — the file-missing path is already an empty
    board, and a book without a date keeps its previous behaviour.
    """
    book = str(book_asof or "").strip()[:10]
    report = str(report_asof or "").strip()[:10]
    if not book or not report or book >= report:
        return False
    try:
        from datetime import date

        from stock_platform_providers.calendar import get_trading_calendar

        book_day = date.fromisoformat(book)
        report_day = date.fromisoformat(report)
    except (TypeError, ValueError):
        return False
    cal = get_trading_calendar("CN")
    # One session of lag is tolerated: the next session after the book date may
    # still be the report date. Anything later is stale.
    return cal.next_trading_day(book_day) < report_day


def plan_orders(
    book: Sequence[Mapping[str, Any]],
    review: Mapping[str, Any],
    *,
    cap_weight: float | None = DEFAULT_CAP_WEIGHT,
    lot: int = DEFAULT_LOT,
    total_value: float | None = None,
    cost_model: Any | None = None,
    asof: str | None = None,
) -> dict[str, Any]:
    """把复核裁决翻译成具体委托数量。

    ``book`` 是账本行（``rankings.enrich_holdings`` 之后），``review`` 是
    ``review_positions`` 的返回。``total_value`` 缺省时按账本市值合计
    （不含现金）——传总资产可以拿到更贴近账户的权重口径。

    ``cost_model`` 缺省时用 ``portfolio.CostModel()``（佣金万0.854 双边 +
    印花税万5 卖出单边 + ETF 免印花），因为委托全部是卖出腿。每笔委托额外带
    ``fee`` / ``netAmount``：``amount`` 是**毛额**，``netAmount`` 才是真到账。

    每笔委托：``{code, action, reason, qty, price, amount, fee, netAmount,
    weightBefore, weightAfter, available, unsellable, capped}``；``qty == 0``
    表示不动。
    """
    if cost_model is None:
        from .portfolio import CostModel  # local: keep module import-light

        cost_model = CostModel()

    rows = [r for r in (book or []) if isinstance(r, Mapping)]
    report_asof = asof if asof is not None else (review or {}).get("asof")
    book_asof = next(
        (str(r.get("holdings_asof") or "").strip() for r in rows if r.get("holdings_asof")),
        "",
    )
    stale = holdings_book_stale(book_asof, report_asof)
    verdicts = {
        _code_of(r): r
        for r in ((review or {}).get("rows") or [])
        if isinstance(r, Mapping)
    }

    priced: list[tuple[Mapping[str, Any], float, int, int]] = []
    for row in rows:
        code = _code_of(row)
        px = _f(row.get("price"))
        qty = _f(row.get("qty"))
        if not code or px is None or px <= 0 or qty is None or qty <= 0:
            continue
        avail = _f(row.get("available_qty"))
        avail_i = int(qty) if avail is None else max(int(avail), 0)
        priced.append((row, px, int(qty), avail_i))

    total = _f(total_value)
    if total is None or total <= 0:
        total = sum(px * qty for _, px, qty, _ in priced)
    total = total or 0.0
    cap = _f(cap_weight)
    cap_value = cap * total if (cap is not None and cap > 0 and total > 0) else None

    orders: list[dict[str, Any]] = []
    for row, px, qty, avail in priced:
        code = _code_of(row)
        verdict = verdicts.get(code) or {}
        action = str(verdict.get("action") or "hold")
        reason = verdict.get("reason")
        mv = px * qty
        weight_before = (mv / total) if total > 0 else None

        sell_qty = 0
        order_action = "none"
        capped = False

        # ADR 0099: a book more than one session behind the report still says
        # what the rules think, but it must not name a share count. The
        # 2026-11-09 order was produced from exactly such a book.
        if stale:
            order_action = "stale"
            reason = _STALE_REASON
        elif action == "exit":
            sell_qty = _floor_lot(avail, lot)
            order_action = "exit"
            if verdict.get("deferred"):
                order_action = "exit_deferred"
        elif cap_value is not None and mv > cap_value:
            excess = mv - cap_value
            sell_raw = excess / px
            sell_qty = min(_ceil_lot(sell_raw, lot), _floor_lot(avail, lot))
            order_action = "trim" if sell_qty > 0 else "none"
            capped = True
            reason = reason or (
                f"单票权重 {weight_before * 100:.2f}% 超过上限 {cap * 100:.0f}%（缩到上限）"
                if weight_before is not None
                else "超过单票权重上限"
            )

        remaining = qty - sell_qty
        amount = sell_qty * px
        fee = float(cost_model.costs(amount, code, is_buy=False)) if amount > 0 else 0.0
        orders.append(
            {
                "code": code,
                "name": row.get("name"),
                "action": order_action,
                "ruleAction": action,
                "reason": reason,
                "qty": sell_qty,
                "heldQty": qty,
                "available": avail,
                "unsellable": qty - avail,
                "price": px,
                "amount": round(amount, 2),
                "fee": round(fee, 2),
                "netAmount": round(amount - fee, 2),
                "weightBefore": None if weight_before is None else round(weight_before, 6),
                "weightAfter": (
                    None
                    if not total
                    else round((remaining * px) / total, 6)
                ),
                "remainingQty": remaining,
                "capped": capped,
                "stale": stale,
                "assetClass": verdict.get("asset_class") or row.get("asset_class"),
            }
        )

    actionable = [o for o in orders if o["qty"] > 0]
    return {
        "environment": "SIMULATE",
        "liveTradingEnabled": False,
        "ok": True,
        "capWeight": cap,
        "lot": lot,
        "totalValue": round(total, 2),
        "orders": orders,
        "counts": {
            "sell": len(actionable),
            "exit": sum(1 for o in actionable if o["action"].startswith("exit")),
            "trim": sum(1 for o in actionable if o["action"] == "trim"),
            "none": len(orders) - len(actionable),
        },
        "totalAmount": round(sum(o["amount"] for o in actionable), 2),
        "totalFee": round(sum(o["fee"] for o in actionable), 2),
        "totalNetAmount": round(sum(o["netAmount"] for o in actionable), 2),
        "stale": stale,
        "staleReason": _STALE_REASON if stale else None,
        "bookAsof": book_asof or None,
        "reportAsof": str(report_asof or "") or None,
        "costModel": {
            "commissionRate": getattr(cost_model, "commission_rate", None),
            "stampSellRate": getattr(cost_model, "stamp_sell_rate", None),
            "minCommission": getattr(cost_model, "min_commission", None),
            "etfStampExempt": getattr(cost_model, "etf_stamp_exempt", None),
        },
        "disclaimer": (
            "数量按整手取整；exit=全部可卖，trim=减到单票上限；"
            "amount 为毛额，netAmount 已扣佣金(万0.854)与印花税(万5，ETF 免)；"
            "不产生加仓建议。SIMULATE，非投资建议。"
        ),
    }


__all__ = ["DEFAULT_CAP_WEIGHT", "DEFAULT_LOT", "plan_orders"]
