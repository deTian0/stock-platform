# 策略档位运维说明（ADR 0100）

> **状态**：Accepted（默认 `baseline`；`attack` / `defense` 为显式 opt-in，**观察中**）  
> **ADR**：[`../architecture/0100-strategy-tracks.md`](../architecture/0100-strategy-tracks.md)  
> **红线**：不改出厂默认（`W_DEFAULT`、`ExitPolicy()`、`trail_tp=False`）；执行层仅 `SIMULATE`（`liveTradingEnabled=False`）。

## 档位一览

| 档位 id | 标签 | 别名 | 权重 | 退出规则 | 现状 |
|---------|------|------|------|----------|------|
| `baseline`（默认） | 基线档 | — | `W_DEFAULT`（vol 0.5 / rev 0.5） | 出厂退出 | 出厂默认 |
| `attack` | 进攻档 | `trail_tp`, `trail-tp`, `aggressive` | `W_DEFAULT` | `trail_tp=True` | 观察中（回测内样本表现见 ADR 0100） |
| `defense` | 防守档 | `mom30`, `mom-30`, `defensive` | `W_S2`（vol 0.4 / rev 0.3 / mom 0.3） | 出厂退出 | 观察中（回测内样本表现见 ADR 0100） |

> 档位内记录的数字均为回测内样本表现，不是前向证据；前向账本未达预登记阈值前一律「观察中」。

## 如何选档

### 1. 日流水线 CLI（`stock-platform-daily`）

不传 `--track` 即出厂 `baseline`（与改动前逐位一致）：

```powershell
# 出厂基线档（默认）
stock-platform-daily --provider replay --fixtures <path> --asof 2026-12-04

# 显式指定防守档（可用 id / 别名 / 中文标签）
stock-platform-daily --provider replay --fixtures <path> --asof 2026-12-04 --track defense
stock-platform-daily --provider replay --fixtures <path> --asof 2026-12-04 --track mom30
```

- 传入未登记的档名会直接报错退出（退出码 2），不会静默回落到 `baseline`。
- `--track` 在日流水线中只切换打分权重并在简报 JSON 中写入 `track` / `trackLabel` / `trackExit`；③B 持仓审阅的 `trail_tp` 仍沿用 [`lvrev-trail-tp.md`](lvrev-trail-tp.md) 显式开关。

### 2. Python / 回放与配置对比

```python
from stock_platform_research.strategy_tracks import ensure_momentum, run_track

feats = ensure_momentum(raw_feats)  # 防守档需要 momentum 列；非破坏性
res = run_track(feats, track="defense")
```

配置化对比可直接使用仓内打包配置：
- `packages/research/src/stock_platform_research/strategy_configs/lvrev-attack-v1.json`
- `packages/research/src/stock_platform_research/strategy_configs/lvrev-defense-v1.json`

## 如何回滚

1. **停止使用非默认档**：去掉 `--track` 参数（或改为 `--track baseline`）。
2. 若曾同时开启 `STOCK_PLATFORM_LVREV_TRAIL_TP=1`，按 [`lvrev-trail-tp.md`](lvrev-trail-tp.md) 删掉该环境变量。
3. **无需改代码、无需发版**：出厂默认始终是 `baseline`（`W_DEFAULT` + `ExitPolicy()`）。

## 交叉链

- ADR 0100：[`../architecture/0100-strategy-tracks.md`](../architecture/0100-strategy-tracks.md)
- `trail_tp` 运维：[`lvrev-trail-tp.md`](lvrev-trail-tp.md)
- 现行快照：[`../STATUS.md`](../STATUS.md)
