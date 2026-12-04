# 前向判定协议（M49）

> 状态：**Active（阈值待人工签核确认；代码只读评审已落）**。编写日期 2026-12-04。  
> 基线：`v4.16.0` / ADR [`0077`](../architecture/0077-strategy-adoption-gate.md)（Y1）· [`0093`](../architecture/0093-multi-strategy-shadow-board.md) · [`0098`](../architecture/0098-shadow-explanation-and-paper-capital.md) · [`0099`](../architecture/0099-paper-auto-ledger.md) · [`0100`](../architecture/0100-strategy-tracks.md)。  
> **本文件只写标准，不写结论。** 样本未达门槛前一律「不足」；达到门槛后按阈值给 `pass` / `fail` / `watch`，不改任何出厂默认。

## 1. 目的

在样本积累**之前**把「何时、凭什么」判定写死，杜绝事后调参。四条前向账本共用同一套事前登记规则；评审命令只读、零写入账本。

## 2. 全局硬约束

| 约束 | 含义 |
|------|------|
| 最小样本 | **不得低于** `MIN_MEANINGFUL_SAMPLE = 20`（`performance.py` SSOT） |
| 样本不足 | 结论只能是 `insufficient`，**禁止**方向性措辞 |
| 基准 | 须经 F1 身份校验（ADR [`0090`](../architecture/0090-benchmark-identity-and-sh-fund-prefix.md)）；不可用 → 超额标 `unavailable`，**不填 0** |
| 费用 / 本金 | 自动账与 tracks 前向：本金 **20,000**、`CostModel`、下一交易日收盘（`fill_lag_days=1`）；回测 5 万 / 当日收盘默认**不动** |
| 不改默认 | 本协议与 CLI **绝不**修改 `W_DEFAULT`、出厂 `ExitPolicy`、`trail_tp` 默认关、回测成交、账本写入逻辑 |
| 话术 | 样本内回测只能写「回测内样本表现」；前向未过阈值一律「观察中」 |

## 3. 阈值来源（事前登记）

阈值**先于**看前向结果固定，口径对齐 Y1 `AdoptionRule`（ADR 0077）与平台既有样本门槛：

| 字段 | 默认值 | 依据 |
|------|--------|------|
| `min_sample` | `20` | `MIN_MEANINGFUL_SAMPLE` |
| `min_sharpe` | `0.05` | 与 Y1 `min_sharpe_margin` 同量级的绝对地板（相对 0） |
| `max_drawdown_floor` | `−0.25` | 基线回测内样本回撤约 −0.21（ADR 0100）；留 4pp 缓冲作失败线，**不是**通过目标 |
| `min_win_rate` / `min_up_rate` | `0.40` | 低于硬币水平视为观察/失败带 |
| `max_turnover_per_year` | `150` | attack 回测内约 119；天花板防异常换手，**不是**优化目标 |
| `min_total_return` / `min_avg_return` | `0` | 费用净额后不亏为通过线 |
| `fail_avg_return` | `−0.02` | 决策账本平均持有收益触及此线 → `fail` |
| `fail_up_rate` | `0.35` | 上涨占比过低 → `fail` |
| `min_sharpe_margin` | `0.05` | **原样引用** Y1 |
| `max_drawdown_tolerance` | `0.05` | **原样引用** Y1 |
| `max_winrate_drop` | `0.05` | **原样引用** Y1 |

相对臂（`paper_auto_trail_tp`、`track_attack`、`track_defense`）必须同时满足绝对闸门 **与** 相对 baseline/factory 的 Y1 三边际。

**明确不做的事**：不为让 attack 档「看起来能过」而单独放宽任何一行。

## 4. 四条账本

### 4.1 影子终榜 A / B

| 项 | Set A（硬仲裁） | Set B（顾问排序） |
|----|-----------------|-------------------|
| 路径 | `local/shadow/shadow_decisions.jsonl` | 同文件 `setB` 字段 |
| 起算日 | `2026-11-04`（STATUS / ADR 0093） | 同左 |
| 口径 | 主绩效 `compute_performance`（默认持有 `5d`）；与 `recommend_decisions` 物理隔离、不混算 | top-half vs bottom-half 利差；无顾问字段 → `available=false` |
| 费用 | **未扣**（决策账本） | 同左 |
| 样本 | 已结算笔数 ≥ 20 | 有顾问字段的有效样本 ≥ 20 |
| 基准 | 默认中证500（`000905`，可 `STOCK_PLATFORM_BENCHMARK_SYMBOL`）；F1 失败 → alpha unavailable | 不适用 |
| 通过 | `avg_return ≥ 0` 且 `up_rate ≥ 0.40` | `topMinusBottom > 0` |
| 失败 | `avg_return ≤ −0.02` 或 `up_rate < 0.35` | `topMinusBottom ≤ −0.02` |
| 否则 | `watch` | `watch` |

### 4.2 自动模拟账两臂

| 项 | factory（现行出场） | trail_tp 臂 |
|----|---------------------|-------------|
| 路径 | `local/paper_auto/{book.json,equity.jsonl}` | 同目录，`arm=trail_tp` |
| 起算日 | ADR 0099 落地日 `2026-11-21` | 同左 |
| 口径 | 只买生产榜 ②A；`CostModel`；`fill_lag_days=1`；本金 2 万 | 同左 + `ExitPolicy(trail_tp=True)`；**不读**生产 env |
| 样本 | `equity.jsonl` 中该臂互异 `asof` 数 ≥ 20 | 同左 |
| 比较基准 | 经 F1 的指数（aux / market）；不可用则超额 unavailable | 相对 **factory** 臂用 Y1 三边际 |
| 通过 | 夏普 ≥ 0.05、回撤 ≥ −0.25、胜率 ≥ 0.40、换手 ≤ 150、总收益 ≥ 0 | 绝对全过 **且** 相对 factory 过 Y1 边际 |
| 失败 | 回撤 < −0.25，或夏普 < 0，或总收益 ≤ −0.02，或胜率 < 0.35；相对臂回撤恶化超容差 | 同左 |

### 4.3 tracks 三档

| 项 | baseline | attack / defense |
|----|----------|------------------|
| 路径（预留） | `local/tracks/baseline/{book.json,equity.jsonl}` | `local/tracks/{attack,defense}/…` |
| 起算日 | `2026-12-04`（ADR 0100） | 同左 |
| 口径 | 与自动账相同的费用/成交/本金；档位定义见 ADR 0100 | 相对 **baseline** 用 Y1 三边际 |
| 样本 | 前向 asof ≥ 20；**缺文件 ⇒ insufficient** | 同左 |
| 证据边界 | ADR 0100 表内数字仅为**回测内样本**，不得写入本协议的通过结论 | 同左 |

> M49 **不**实现 tracks 前向写入器；只预留路径与评审。缺账本时结论恒为不足。

### 4.4 手工模拟舱（仅参考）

| 项 | 内容 |
|----|------|
| 路径 | `local/paper_cabin/state.json` |
| 起算日 | `2026-11-08`（本仓模拟舱启用） |
| 角色 | **`reference_only`** — 永不作为采纳 / 改默认依据 |
| 样本 | fills 条数仅作展示；不够也不给 pass/fail |

## 5. 评审节奏

| 项 | 值 |
|----|----|
| 协议版本 | `2026-12-04` |
| **首次真实评审日期** | **`2026-12-08`**（写入 STATUS「下一刀」） |
| 复评节奏 | 每新增 20 笔已结算样本，或每月一次，取较晚者 |
| 命令 | `stock-platform-forward-review`（只读） |

```powershell
# 空 local/ 亦应全部 insufficient / reference_only
stock-platform-forward-review --benchmark-unavailable
stock-platform-forward-review --json --out local/forward_review.json
```

## 6. 裁决枚举

| verdict | 含义 |
|---------|------|
| `insufficient` | 样本 < 20（或账本/顾问字段缺失）→ **不做方向性结论** |
| `pass` | 样本充足且绝对（+相对，若适用）闸门全过 |
| `fail` | 触及失败阈值 |
| `watch` | 样本充足但未同时满足通过/失败带 → 继续观察 |
| `reference_only` | 手工舱专用 |

## 7. 非目标

- 不改账本写入、不改日循环、不改出厂默认、不引入 live。
- 不做参数寻优；不把回测内样本数字升级成前向「已验证」。
- 不新增外部通知渠道（告警留给 M52）。

## 8. 代码单点

- `packages/research/src/stock_platform_research/forward_review.py`
- CLI：`stock-platform-forward-review`
- 测试：`packages/research/tests/test_forward_review.py`
