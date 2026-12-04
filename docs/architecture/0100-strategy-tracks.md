# 0100 — 策略档位（tracks：baseline / attack / defense）

- **状态**：Accepted
- **日期**：2026-12-04
- **相关**：ADR [`0035`](0035-strategy-config-compare.md)（策略配置化与 PIT 对比）· [`0094`](0094-lvrev-trail-tp-exit.md)（`trail_tp` 出厂默认关）· [`0099`](0099-paper-auto-ledger.md)（自动模拟账双臂观察）· 运维 [`../ops/strategy-tracks.md`](../ops/strategy-tracks.md)

---

## 背景

在 lvrev 退出规则（ADR 0094 `trail_tp`）与多因子权重实验（`W_S2` 动量 30%）之后，研究侧形成了三组有明确语义的组合：出厂基线、加移动止盈的进攻组合、加动量权重的防守组合。此前这些参数散落在环境变量、CLI 标志与 JSON 配置中，容易出现「选股用了 A 组权重、回放用了 B 组退出」或「未知名称静默回落到基线」的漂移。

需要一个单一真源的档位注册表，让日循环、策略配置与回放共用同一套定义，同时保持**出厂默认不变**、**不传档与改动前逐位一致**。

## 决策

1. **单一真源**：`stock_platform_research.strategy_tracks` 定义不可变 `TrackSpec` 与注册表 `TRACKS`（`TRACK_IDS = ("baseline", "attack", "defense")`），每个档位绑定「因子权重 × 评分闸门 × 退出规则」：

   | 档位 id | 标签 | 别名 | 权重 | 评分地板 | 退出规则 |
   |---------|------|------|------|----------|----------|
   | `baseline`（**默认**） | 基线档 | — | `W_DEFAULT`（低波 0.5 / 反转 0.5） | 0.80 | 出厂 `ExitPolicy()`（`trail_tp=False`） |
   | `attack` | 进攻档 | `trail_tp`, `trail-tp`, `aggressive` | `W_DEFAULT`（低波 0.5 / 反转 0.5） | 0.80 | `ExitPolicy(trail_tp=True)`（峰值 ≥ +8% 回吐 ≥ 5% 离场） |
   | `defense` | 防守档 | `mom30`, `mom-30`, `defensive` | `W_S2`（低波 0.4 / 反转 0.3 / 动量 0.3） | 0.80 | 出厂 `ExitPolicy()`（需 `momentum` 列） |

2. **默认档与逐位兼容**：
   - `DEFAULT_TRACK = "baseline"`。调用方不传 `track`（或传 `None` / 空串）时走 `baseline`，`daily_pipeline` 显式向下传 `weights=None`，与 ADR 0100 之前逐位一致。
   - `panel._compute_features` 补充 `momentum` 列（10 日复权收益），供防守档消费；权重中动量为 0 时不进入合成分，不影响基线输出。
   - 离线回放前可通过 `ensure_momentum(frame)` 非破坏性补列（已有则原样返回，不就地改写调用方 DataFrame）。
3. **未知档名显式报错**：`resolve_track_id` 接受规范 id、别名与中文标签；遇到未知名称必须抛 `ValueError`（CLI 退出码 2），**禁止**静默回落到 `baseline`。
4. **策略配置对齐**：
   - `strategy_config.StrategyConfig` 新增可选 `exit`、`track` 字段与只读属性 `exit_policy`（每次访问返回独立 `ExitPolicy` 副本；空 `exit` 等价出厂 `ExitPolicy()`；未识别字段忽略）。
   - 仓内提供 `strategy_configs/lvrev-attack-v1.json` 与 `strategy_configs/lvrev-defense-v1.json`，并通过单测锁定其 `weights` / `gates.min_pick_score` / `exit` / `exit_policy` 与 `strategy_tracks.TRACKS` 一致。
5. **边界**：
   - `daily_cli --track` 与 `run_daily_pipeline(track=...)` 只改变打分权重并在 brief payload 记录 `track` / `trackLabel` / `trackExit`；**不修改**出厂 `ExitPolicy()` 默认、**不修改** `W_DEFAULT`、**不引入**任何 live 交易路径（仍 `SIMULATE`、`liveTradingEnabled=False`）。

## 证据口径与局限

各档 `TrackSpec.evidence` 记录的均为**回测内样本表现**（2021-01-04 ~ 2026-11-30，共享 `book_replay`，初始 5 万，`max_positions=15`，`max_picks_per_day=8`，`min_pick_score=0.80`）：

| 档位 | 回测内总收益 | 回测内最大回撤 | 回测内夏普 | 胜率 | 成交笔数 | 年均换手 |
|------|--------------|----------------|------------|------|----------|----------|
| `baseline` | 42.99% | −20.88% | 0.518 | 44.01% | 568 | 100.0 |
| `attack` | 69.37% | −19.24% | 0.735 | 51.92% | 676 | 119.0 |
| `defense` | 42.96% | −11.88% | 0.740 | 47.67% | 300 | 52.8 |

**局限（必须如实标注）**：
- 上述数字均为历史样本内回测结果，**不是前向证据**；前向证据达到预登记判定阈值前，三档均处于「观察中」，不得表述为「已验证」或「可上实盘」。
- 存在历史样本选择与多重比较偏差；后续需在前向账本与成本/容量真实性体检（M49 / M50）下独立检验。

## 后果

- 档位权重与退出规则有单一真源（`strategy_tracks.py`），JSON 配置与注册表由测试锁死，避免漂移。
- 生产默认路径零变化；不传 `--track` 时输出与改动前一致。
- 传入错误档名会在入口立刻失败，不会静默按基线跑出误导性结果。

## 回滚方式

1. **运行态回滚（无需改代码）**：去掉命令行 `--track` 参数（或不传 `track=`），日循环立即回到出厂 `baseline`。
2. **配置与代码回滚**：移除 `strategy_configs/lvrev-attack-v1.json`、`strategy_configs/lvrev-defense-v1.json` 与 `strategy_tracks.py`，并恢复 `daily_cli` / `daily_pipeline` / `brief` / `batch` / `panel` / `strategy_config` 的可选参数；因出厂默认未改，不影响既有账本与下游消费者。
