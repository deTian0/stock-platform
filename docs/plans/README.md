# 计划与路线图文档

> **现行快照**：[`../STATUS.md`](../STATUS.md)（`v4.16.1`）。本目录只放**仍有效**的计划。已落地的 v4.2–v4.4 交接在 [`../archive/`](../archive/README.md)。  
> **SSOT**：`docs/`。原 `.cursor/plans/*.md` 仅保留指向此处的短链索引。

| 文档 | 说明 | 状态（摘要） |
|------|------|----------------|
| [post-v4.15-milestones.md](post-v4.15-milestones.md) | v4.15 之后 M48–M53 施工单与红线 | M48 done → M49 done（本轮）→ 下一刀 M51 |
| [forward-evidence-protocol.md](forward-evidence-protocol.md) | 前向判定协议：四条账本事前阈值 + 只读评审 CLI | **Active**（阈值待签核；首次评审 2026-12-08） |
| [workspace-projects-capability-inventory.md](workspace-projects-capability-inventory.md) | 工作区八仓能力盘点（合并输入，不实施） | 盘点日 2026-09-15 |
| [capability-domain-merge-roadmap.md](capability-domain-merge-roadmap.md) | 按能力域合并路线图（非整仓） | Now/Next/Later 余量已 done；M-E4 实盘仍门禁 |
| [usable-recommend-review-milestones.md](usable-recommend-review-milestones.md) | 真实可用「选股推荐 + 复盘」U1–U8 | done |
| [market-report-dashboard-merge-milestones.md](market-report-dashboard-merge-milestones.md) | 情报看板 Skill 配方吸收（MR-1…） | **v3.12.5：MR-1…MR-5 done**；M-E4 仍门禁 |
| [m-d1-capability-gap-matrix.md](m-d1-capability-gap-matrix.md) | M-D1：能力矩阵 × Skill 端点缺口对照 | done |
| [m-r1-tsp-backtest-first-knife.md](m-r1-tsp-backtest-first-knife.md) | M-R1：TSP 回测首刀选型（walk-forward） | done |
| [m-a1-tradingagents-portability.md](m-a1-tradingagents-portability.md) | M-A1：TradingAgents 可移植清单 | done |
| [trading-system-roadmap.md](trading-system-roadmap.md) | 自有线路线图（G/B/S/X/L/C/R/T/Y 九域） | 现行开放项见 [`../STATUS.md`](../STATUS.md)：`T3` → `v4.14.0`；`R5` 等生产侧 ETF 回补；`Y2` 等人工签核。G/B/S/X/C 与 R1–R4、T1–T2、Y1、Y3、L1 已 done |
| [dual-line-responsibility.md](dual-line-responsibility.md) | 双线职责边界（引擎线 ↔ 平台线，`C1`） | done |
| [duplicate-implementation-convergence.md](duplicate-implementation-convergence.md) | `C3` 双线重复实现收敛清单（18 项，只定边界不删代码） | done（`v4.6.2`，由 `R2` 收口） |
| [b3-cost-model-milestone.md](b3-cost-model-milestone.md) | B3：费用与摩擦模型对齐（里程碑方案） | done（`v3.13.3`） |
| [../archive/README.md](../archive/README.md) | v4.2.0–v4.4.0 交接（下一块砖均已落地） | 归档 |
| [digest-pre-post-redesign.md](digest-pre-post-redesign.md) | 每日简报「盘前 / 盘后」重构（展示分线 + 运行日 OHLC + ②A/②B 双 profile 二次精选 + ③B 详解） | **done（`v4.13.0`）**；`T3` 顺延 `v4.14.0` |
| [opensource-sanitization.md](opensource-sanitization.md) | 开源化前的私密收束（脱敏、`local/`、配置、tag、历史身份）。平行准备线，不替代下一刀 `T3` | **本地收束 + 远端历史消毒已执行；公开开源发布仍延后** |
| [llm-vs-deterministic-boundary.md](llm-vs-deterministic-boundary.md) | LLM vs 确定性主链边界（实测路径 + 包/导入收口） | **第一刀 done**（ADR [`0088`](../architecture/0088-llm-sidecar-package-boundary.md)）；提供商见 ADR [`0089`](../architecture/0089-llm-provider-selection.md) |
| [next-milestones-t3-cli-y2-fix-r5.md](next-milestones-t3-cli-y2-fix-r5.md) | F1 · T3 · A1 · R5-P · Y2 | F1/T3/A1/R5-P 代码已落；**Y2** 等签核；全量 R5 等生产回补 |
| [multi-strategy-final-board.md](multi-strategy-final-board.md) | 多策略五校 → 硬 Round2 → Final Board → **仅影子账本**；双轨仲裁 A/B；升级走 Y1→Y2 | **MVP 已落**（ADR [`0093`](../architecture/0093-multi-strategy-shadow-board.md)；S1/S2/S5 stub；不改出厂）；§11 记录 S1/S5 仲裁偏置（已离线对照，维持 D；见 ADR 0093 增补） |
| [shadow-s4-s5-diagnosis.md](shadow-s4-s5-diagnosis.md) | 影子终榜 S4（短动量）/ S5（资金流）选股质量诊断：Round1 池前向收益、IC、退出模拟、根因与处置建议 | 诊断完成（2026-11-06）；处置待签核，未改代码默认 |
| [shadow-s3-decomposition.md](shadow-s3-decomposition.md) | 影子 S3 学派收益的 alpha / beta 拆解（对中证500/1000/沪深300 与大小盘差 OLS，NW t，事先登记判定） | **结论：未证明选股 alpha**（§8）；只读诊断，不改默认 |
| [lvrev-enhancement.md](lvrev-enhancement.md) | lvrev 增强实验：Round2 二轮过滤 / 大势闸门 / 退出规则（分档止损、移动止盈、时间止损），通过标准跑数前登记 | 结果：仅 `trail_tp` 四条全过 → ADR [`0094`](../architecture/0094-lvrev-trail-tp-exit.md) Accepted（opt-in）；其余不通过；出厂默认仍关 |
| [lvrev-entry-filter.md](lvrev-entry-filter.md) | lvrev 候选过滤 / 再入场冷静期（near_limit7 / amount50m / cooldown5），四条标准事先登记 | **三变体均不通过**；出厂不变；CLI `stock-platform-lvrev-filter` |
| [midday-session.md](midday-session.md) | 午间休盘简报会话 `midday`（分钟现价、手动 CLI） | ADR [`0096`](../architecture/0096-midday-digest-session.md)；手动触发，不装 schtask |
| [s2-event-theme-data.md](s2-event-theme-data.md) | S2 事件/主题数据源盘点（PIT 可回放 vs 仅当日截面）与分阶段接入 | 规划（未实现抓取） |
| [momentum-breakout-school.md](momentum-breakout-school.md) | 强势股 / 突破学校 S6：诊断 lvrev 为何漏掉大涨股，三变体（盘整突破 / 突破+大势 / 低位首板）E0 事件研究 → E1 组合回测 → E2 影子前向，标准事先登记 | **Proposed**（2026-12-07；未实现；不改出厂） |

## 与其它文档的关系

- 现行快照：[`../STATUS.md`](../STATUS.md)  
- 历史里程碑叙事：[`../ROADMAP.md`](../ROADMAP.md)  
- 已落地交接：[`../archive/README.md`](../archive/README.md)  
- 上游红线：[`../upstream-archive.md`](../upstream-archive.md)  
- 上游配方摘要：[`../upstream/`](../upstream/)  
