# 自动模拟账

> ADR [`0099`](../architecture/0099-paper-auto-ledger.md)。与手工模拟舱 [`paper-cabin.md`](paper-cabin.md) 不是一本账。

每天 18:30 回补成功后，把**生产榜 ②A**按规则自动买卖一遍，用来回答「扣费之后到底赚不赚」。

| 项 | 取值 |
|---|---|
| 落盘 | `local/paper_auto/`（`book.json` 最新状态，`equity.jsonl` 逐日净值） |
| 本金 | 20,000（ADR 0098；回测的 50,000 不动） |
| 买入 | 只买生产榜 ②A（`brief["picks"]`）。二次精选与影子终榜不进 |
| 卖出 | `rules.evaluate_exit`，与 ③B 同一个函数 |
| 费用 | `portfolio.CostModel`（佣金万 0.854、印花税万 5、ETF 免） |
| 成交 | 下一交易日收盘。库里没有开盘价，这是目前能做的较严口径 |
| 第二臂 | `trail_tp`：浮盈到过 +8% 后从高点回撤 5% 离场。只在这本账里观察，生产 ③B 与出厂回测默认仍关 |

不写 `local/holdings.json`，也不写 `local/paper_cabin/state.json`。失败只在回补日志里留一行，不改回补本身的退出码。

手跑：

```text
stock-platform-paper-auto --briefs-dir local/refresh/briefs --db <market.db>
```

同一天重跑会覆盖当天的净值行，不追加重复记录。
