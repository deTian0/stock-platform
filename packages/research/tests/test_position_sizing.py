"""持仓数量折算（ADR 0081）—— ③B 必须给出可执行股数。

覆盖三条不变量：

1. ``exit`` 裁决 ⇒ 卖出**全部可卖**股数，且不超过 ``available_qty``；
2. 超单票上限 ⇒ 按整手减到上限，剩余权重必须真的落到上限以内；
3. **永不产生 add** —— 账本缺少组合目标权重，任何买入量都是编的。
"""

from __future__ import annotations

import pytest

from stock_platform_research.position_sizing import (
    DEFAULT_CAP_WEIGHT,
    DEFAULT_LOT,
    holdings_book_stale,
    plan_orders,
)


def _row(code, qty, price, entry=10.0, avail=None, name=None):
    row = {
        "code": code,
        "name": name or code,
        "qty": qty,
        "entry_price": entry,
        "price": price,
        "asset_class": "stock",
    }
    if avail is not None:
        row["available_qty"] = avail
    return row


def _review(*rows):
    return {"rows": list(rows)}


def test_exit_sells_every_sellable_share():
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    review = _review(
        {"code": "000533", "action": "exit", "reason": "stop_loss(-15.1%)", "ret_pct": -15.08}
    )
    plan = plan_orders(book, review)
    order = plan["orders"][0]
    assert order["action"] == "exit"
    assert order["qty"] == 900
    assert order["amount"] == 7803.0
    assert order["remainingQty"] == 0
    assert order["reason"] == "stop_loss(-15.1%)"


def test_exit_never_exceeds_available_shares():
    # 今日买入 100 股（T+1 冻结）⇒ 只能卖掉可用的那一部分。
    book = [_row("000553", 500, 4.91, avail=400)]
    review = _review({"code": "000553", "action": "exit", "reason": "stop_loss(-9.0%)"})
    order = plan_orders(book, review)["orders"][0]
    assert order["qty"] == 400
    assert order["unsellable"] == 100
    assert order["remainingQty"] == 100


def test_over_cap_trim_lands_inside_cap_in_whole_lots():
    # 市值 7803 / 总市值 10503.6 = 74.3%，上限 20% ⇒ 必须减到 20% 以内。
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    review = _review({"code": "000533", "action": "hold", "ret_pct": -15.08})
    plan = plan_orders(book, review)
    order = plan["orders"][0]
    assert order["action"] == "trim"
    assert order["capped"] is True
    assert order["qty"] % DEFAULT_LOT == 0
    assert order["weightAfter"] <= DEFAULT_CAP_WEIGHT
    assert order["reason"].startswith("单票权重")


def test_under_cap_hold_produces_no_order():
    book = [
        _row("600963", 500, 3.38, avail=500),
        _row("000553", 100, 4.91, avail=0),
    ]
    review = _review(
        {"code": "600963", "action": "hold", "ret_pct": -1.52},
        {"code": "000553", "action": "hold", "ret_pct": -0.20},
    )
    # 用真实账户总资产做分母，否则只有两只票的账本会把它们的权重算到 77%。
    plan = plan_orders(book, review, total_value=10513.53)
    assert all(o["qty"] == 0 for o in plan["orders"])
    assert plan["counts"]["sell"] == 0
    assert plan["totalAmount"] == 0.0


def test_no_add_is_ever_produced():
    # 权重远低于上限也绝不补仓（没有目标权重，买入量无处推导）。
    book = [_row("000553", 100, 4.91, avail=0)]
    review = _review({"code": "000553", "action": "hold", "ret_pct": -0.2})
    plan = plan_orders(book, review)
    assert all(o["action"] != "add" for o in plan["orders"])
    assert plan["counts"]["trim"] == 0


def test_exit_beats_cap_trim():
    # 同时满足 exit 与超上限时，按 exit 全清，而不是只 trim 到上限。
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    review = _review({"code": "000533", "action": "exit", "reason": "stop_loss(-15.1%)"})
    order = plan_orders(book, review)["orders"][0]
    assert order["action"] == "exit"
    assert order["remainingQty"] == 0


def test_rows_without_price_are_skipped_not_guessed():
    book = [{"code": "588080", "qty": 400, "price": None}]
    plan = plan_orders(book, _review({"code": "588080", "action": "hold"}))
    assert plan["orders"] == []


def test_total_value_override_changes_weights():
    book = [_row("000533", 900, 8.67, avail=900)]
    review = _review({"code": "000533", "action": "hold"})
    small = plan_orders(book, review, total_value=10503.6)["orders"][0]
    big = plan_orders(book, review, total_value=21007.2)["orders"][0]
    assert small["weightBefore"] > big["weightBefore"]
    assert small["qty"] > big["qty"]


def test_sell_orders_carry_fee_and_net_amount():
    """ADR 0098: amount 是毛额，netAmount 才是真到账（佣金万0.854 + 印花税万5）。"""
    book = [
        _row("000533", 500, 10.10, entry=11.456, avail=500),
        _row("588080", 100, 1.314, entry=2.243, avail=100),
    ]
    review = _review(
        {"code": "000533", "action": "exit", "reason": "stop_loss(-11.8%)"},
        {"code": "588080", "action": "exit", "reason": "stop_loss(-41.4%)"},
    )
    plan = plan_orders(book, review, lot=100)
    by_code = {o["code"]: o for o in plan["orders"]}

    stock = by_code["000533"]
    assert stock["amount"] == pytest.approx(5050.0)
    # fee / netAmount 落库时四舍五入到分，故用 abs 容差。
    assert stock["fee"] == pytest.approx(5050.0 * (0.0000854 + 0.0005), abs=0.01)
    assert stock["netAmount"] == pytest.approx(stock["amount"] - stock["fee"], abs=0.01)

    # ETF 免印花税，只有佣金腿。
    etf = by_code["588080"]
    assert etf["amount"] == pytest.approx(131.4)
    assert etf["fee"] == pytest.approx(131.4 * 0.0000854, abs=0.01)
    assert etf["fee"] < stock["fee"]

    assert plan["totalFee"] == pytest.approx(stock["fee"] + etf["fee"], abs=0.02)
    assert plan["totalNetAmount"] == pytest.approx(
        5050.0 + 131.4 - plan["totalFee"], abs=0.02
    )
    assert plan["costModel"]["commissionRate"] == pytest.approx(0.0000854)
    assert plan["costModel"]["etfStampExempt"] is True


def test_book_one_session_behind_still_sizes():
    # 2026-11-07 周五 → 2026-11-09 周一是一个交易日，账仍可用。
    assert holdings_book_stale("2026-11-06", "2026-11-09") is False
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    book[0]["holdings_asof"] = "2026-11-06"
    review = _review({"code": "000533", "action": "exit", "reason": "stop_loss(-15.1%)"})
    order = plan_orders(book, review, asof="2026-11-09")["orders"][0]
    assert order["qty"] == 900
    assert order["stale"] is False


def test_book_more_than_one_session_behind_gives_no_shares():
    # 2026-11-09 的错单：账停在上上个交易日，仍报出可执行股数。
    assert holdings_book_stale("2026-11-05", "2026-11-09") is True
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    book[0]["holdings_asof"] = "2026-11-05"
    review = _review({"code": "000533", "action": "exit", "reason": "stop_loss(-15.1%)"})
    plan = plan_orders(book, review, asof="2026-11-09")
    order = plan["orders"][0]
    assert order["qty"] == 0
    assert order["amount"] == 0
    assert order["action"] == "stale"
    assert order["reason"] == "账过期"
    assert plan["stale"] is True
    assert plan["counts"]["sell"] == 0


def test_book_without_a_date_is_not_called_stale():
    # 缺日期不是「过期」：文件缺失走的是空榜，这里保持原行为。
    book = [_row("000533", 900, 8.67, entry=10.21, avail=900)]
    review = _review({"code": "000533", "action": "exit", "reason": "stop_loss(-15.1%)"})
    order = plan_orders(book, review, asof="2026-11-09")["orders"][0]
    assert order["qty"] == 900
    assert order["stale"] is False


def test_zero_qty_orders_have_no_fee():
    book = [_row("600963", 100, 3.65, entry=3.40, avail=100)]
    # cap_weight=None 关掉集中度 trim，才能拿到「不动」的行。
    plan = plan_orders(
        book, _review({"code": "600963", "action": "hold"}), cap_weight=None
    )
    order = plan["orders"][0]
    assert order["qty"] == 0
    assert order["fee"] == 0.0
    assert order["netAmount"] == 0.0
