# v4.15 之后：里程碑 M48–M53 与开发规范

> 状态：**执行中**（M48 done → M49 done → 下一刀 M51）。编写日期 2026-12-04，基线已推进至 `v4.16.1` / `main`。
> 执行者：外部开发模型。本文自包含，按「§4 里程碑」顺序逐个领取，一个里程碑一次提交。
> 现行状态仍以 [`../STATUS.md`](../STATUS.md) 为准；本文只是下一阶段的施工单，完成一项就回写 STATUS，不另开第二份状态文。

## 1. 背景与判断

- M0–M47 已全部 done。工程面（测试、门禁、文档、版本、SIMULATE 边界）成熟，**策略面尚未证明 alpha**：影子终榜夏普 0.198，lvrev 夏普 0.559，S3 拆解 α 为负，Y1 判不采纳，Y2 暂停。
- 工作区有一批**未提交**改动（见 §3），是「双档位 tracks」特性（baseline / attack / defense，计划记为 ADR 0100），尚无文档、无 CHANGELOG、未确认测试。
- `STATUS.md` 停在 2026-11-10，落后于实际。
- 下一阶段**不再开新策略实验**；重点是：收口在途改动 → 攒前向证据 → 预先写好判定标准 → 修真实性（成本/容量） → 降低运维单点。

## 2. 全局规范（每个里程碑都必须遵守）

### 2.1 硬红线（违反即回滚）
1. 执行层只能 SIMULATE，`liveTradingEnabled=False`；**禁止**引入任何 live 券商开关或实盘下单路径。
2. 东财请求必须经 `em_get`；美港不得套用 A 股 T+1 / 涨跌停。
3. 不提交密钥、行情缓存、SQLite 大文件、`local/` 下任何内容。
4. **不改出厂默认**：`W_DEFAULT`、lvrev 出厂退出、`trail_tp` 默认关、回测默认成交与本金、`MIN_MEANINGFUL_SAMPLE`、各类门槛。要改默认必须先有人工签核 + 新 ADR + 全量回测（沿用 STATUS 既有规则）。
5. **不降门槛、不伪造证据、不为让结论「通过」而调参数。**
6. 不碰同花顺真实模拟盘（已放弃）；不再扫描无新假设的过滤 / 仓位贝叶斯参数。
7. 保持改动最小，不处理无关问题，不顺手重构。

### 2.2 工程流程
- 开工前读：`CONTRIBUTING.md`、`docs/STATUS.md`、`docs/versioning.md`、本文对应里程碑。
- **先写测试再写实现**（或同一提交内测试齐全）。新增逻辑必须有 pytest；涉及默认值的必须有「不传参数时输出与改动前逐位一致」的回归测试。
- 提交前必须全绿：
  - 环境：`.venv`，`STOCK_PLATFORM_PROVIDER_PRESET=replay`，清空 `STOCK_PLATFORM_ENGINE_MARKET_DB`
  - `pytest packages apps -q`（基线 1654 passed, 5 skipped；允许新增，不允许新增失败或 skip 无故增加）
  - `scripts/check_docs.ps1`、`scripts/check_versions.ps1`
- 文档规范：
  - 正文只放 `docs/`；新增 ADR 放 `docs/architecture/`，编号顺延（现为 0099，下一个 0100；若 0100 已被占用则取下一个空号），含「背景 / 决策 / 后果 / 回滚方式」。
  - 新增文档要在 `docs/README.md` 登记，`check_docs` 才会过；链接只指向已存在文件。
  - 改口径先写 ADR，再改契约（`docs/contracts/`）。
- 版本与发布：
  - 仅 bug 修复 / 文档 / 运维 → patch；新增能力 → minor。版本号同步：根 `VERSION`、各包 `pyproject.toml`、对应 `__init__.__version__`。
  - 每个版本必须有 `CHANGELOG` 对应节；发版步骤见 `docs/release-checklist.md`。
  - 打 tag 由人工执行，执行者**不 push、不 tag**，只提交到本地 `main` 并汇报。
- 提交规范：Conventional Commits（`feat|fix|docs|test|chore(scope): 中文简述`），一个里程碑一个或少数几个提交，提交信息说明「为什么」。禁止 `--no-verify`、禁止 amend 已有提交、禁止 force。
- 报告规范：每个里程碑结束输出：改了哪些文件、测试数字前后对比、与「验收标准」逐条对照、遗留问题。**有任何验收项不满足，必须明说，不得宣称完成。**
- 遇到本文没覆盖的决策 / 与红线冲突 / 需要改默认值：**停下来问人**，不要自行拍板。

### 2.3 里程碑状态
`pending → in_progress → done`；完成后在 `ROADMAP.md` 追加该里程碑条目，并在 `STATUS.md`「建议的下一刀」中更新。

## 3. 在途改动现状（M48 的输入）

`git status` 显示：

- 已修改：`batch.py`、`brief.py`、`daily_cli.py`、`daily_digest.py`（约 313 行变动，最大）、`daily_pipeline.py`、`hit_tracking.py`、`panel.py`、`performance.py`、`strategy_config.py`、`tests/test_hit_tracking.py`
- 新增（未跟踪）：`strategy_tracks.py`、`strategy_configs/lvrev-attack-v1.json`、`strategy_configs/lvrev-defense-v1.json`

`strategy_tracks.py` 的设计要点（评审时核对，不得改动语义）：
- 三档 = 权重 × 评分闸门 × 退出规则：`baseline`（`W_DEFAULT` + 出厂退出，默认档）、`attack`（`W_DEFAULT` + `trail_tp`）、`defense`（`W_S2` 权重 + 出厂退出，需 `ensure_momentum`）。
- 不传档 = baseline，输出必须与改动前**逐位一致**。
- 未知档名抛 `ValueError`，不得静默回落。
- 档内 `evidence`（2021-01-04~2026-11-30，初始 5 万）：baseline 总收益 42.99% / 回撤 −20.88% / 夏普 0.518；attack 69.37% / −19.24% / 0.735；defense 42.96% / −11.88% / 0.740。**这些是回测内样本数字，不是前向证据，文案中不得写成「已证明」。**

## 4. 里程碑

### M48 — 收口在途改动（tracks 双档）→ 建议 `v4.16.0`
**目标**：把未提交的双档位特性审查、补测、补文档、干净提交，使工作区回到干净。

**任务**
1. `git diff` 全量审查 10 个已改文件，列出每个文件的改动意图；发现与 tracks 无关的改动单独拆出或回退并报告（不要合并进同一提交）。
2. 确认默认路径不变：不传 track 时 `daily` / `brief` / `hit_tracking` / `performance` / digest 输出与改动前一致。补回归测试（可用 replay 夹具对比改动前后输出）。
3. 为 `strategy_tracks.py` 补单测：`resolve_track_id`（id / 别名 / 中文标签 / `None` / 未知抛错）、`TrackSpec.policy()` 返回独立副本、`ensure_momentum` 不就地修改、`run_track` 的 `track` 标记。
4. 校验两个 JSON 配置：能被 `strategy_config.py` 加载，字段与 `strategy_tracks.py` 的 weights / exit 一致（写一个一致性测试，防止两处漂移）。
5. 写 ADR（编号顺延）：档位定义、唯一真源、默认档、回滚方式（不传档 / 配置移除）、证据口径与局限（样本内）。
6. 更新：`CHANGELOG`、版本号（minor）、`docs/README.md` 登记、`STATUS.md` 刷新日期与版本、`ops` 下补一页档位运维说明（如何选档、如何回滚）。
7. 处理换行：`git` 提示若干文件 CRLF→LF 警告，确认是否有仓库约定（`.gitattributes`）；**不要**全仓重写换行，只保证本次改动文件与仓库约定一致。

**验收**
- `git status` 干净；pytest 全绿且不少于 1654 passed；`check_docs` / `check_versions` OK。
- 默认路径回归测试存在且通过。
- 无出厂默认被改动（逐条列出核对）。

### M49 — 前向判定协议（只写标准，不写结论）→ `v4.16.1` · **done**
**目标**：在样本积累前，把「何时、凭什么」判定写死，杜绝事后调参。

**任务**
1. 新增 `docs/plans/forward-evidence-protocol.md`，覆盖四条前向账本：影子终榜 A/B、自动模拟账两臂（现行出场 / `trail_tp`）、tracks 三档、手工模拟舱（仅参考）。
2. 每条账本必须预先写明：
   - 起算日、统计口径（含费用净额、模拟本金 2 万）、成交假设
   - 最小样本（交易日数 / 笔数）。**不得低于现有 `MIN_MEANINGFUL_SAMPLE`**
   - 比较基准（沪深300 / 现有 aux 5 指数，使用经 F1 校验的基准身份）
   - 通过 / 不通过 / 继续观察 的**数值阈值**（超额、回撤上限、夏普、胜率下限、换手上限）
   - 首次评审日期与复评节奏
3. 阈值来源要有依据（引用已有回测数字与 Y1 采纳闸门的既有标准），不得为了让 attack 档「看起来能过」而定制。
4. 实现一个**只读**评审命令（建议 `stock-platform-forward-review`，或并入现有 CLI 子命令）：读取各账本，输出表格 / JSON，逐条给出「样本是否够、当前指标、距阈值多远、结论=不足/通过/不通过」。样本不够时只输出「不足」，不给方向性结论。
5. 单测：样本不足 → 必为「不足」；阈值边界；基准缺失 → 明确报 unavailable 而不是 0。

**验收**
- 协议文档登记在 `docs/README.md`；评审命令可在空 `local/` 下运行并给出「不足」。
- 不修改任何账本写入逻辑与默认值。
- 首次真实评审日期写入 STATUS「下一刀」。

### M50 — 成本 / 容量 / 成交真实性体检（只读诊断）
**目标**：量化回测与前向结果被高估的幅度。

**任务**
1. 新增只读诊断（建议 `packages/research` 内 `realism_check`，CLI 一个子命令）：对 baseline / attack / defense 的回放成交，统计：
   - 买入当日涨停 / 一字板买不进的占比、卖出跌停卖不出的占比
   - 停牌 / 无量日占比
   - 单票成交额 / 当日成交额的占比（按 2 万、5 万、10 万本金分别算容量冲击）
   - 手续费 + 印花税 + 滑点（0 / 5 / 10 bp 三档）对总收益、夏普的敏感度
   - 回测成交假设与前向模拟账实际成交价的偏差分布
2. 输出写入 `docs/plans/realism-check-report.md`（数据报告，含口径与复现命令）；**只报告，不改回测默认成交**。
3. 若发现某档在合理成本下超额消失，如实写入报告并在 STATUS 标注，不得美化。
4. 单测：涨停买不进判定、手续费口径、容量比例计算用小夹具。

**验收**
- 报告含上述 5 类指标及三档本金 / 三档滑点的对比表，附复现命令与数据区间。
- 无默认值变更。

### M51 — 数据层补齐（R5 全量 / aux 增量 / data_quality）
**目标**：补齐已记账的数据缺口，保证前向评审的基准和口径可靠。

**任务**
1. aux 行情增量：把 `stock-platform-aux-market` 增量纳入盘后收口的 best-effort 步骤（沿用 ADR 0097 的收口模式，失败不阻断）；`local/aux_market/` 不入库。
2. `data_quality` 读 aux OHLC 的缺口（STATUS 记「未接」）：接入并对缺口 / 断档 / 重复给 warn，最多 warn，不阻断日循环。
3. R5 全量 ETF 日线回补：先在文档写清生产侧回补步骤与校验（行数、日期连续性、复权口径），**执行回补本身由人工在生产机运行**，代码侧只提供校验命令。
4. 测试：增量幂等（重复跑不重复追加）、缺口检测、失败降级。

**验收**
- 盘后收口含 aux 增量且失败不影响其他步骤（测试覆盖）。
- `loop_health.dataQuality` 可见 aux 状态。
- 不触碰任何出厂默认。

### M52 — 运维去单点化
**目标**：关键运维步骤不依赖 WorkBuddy 这类仓外助手。

**任务**
1. 盘点 `ops/workbuddy-runbook.md` 的五项步骤，每项标注：仓内可调度 / 仍须仓外触发 / 原因。
2. 对「仓内可调度」项，补 `scripts/ops/` 下对应调度预设与 XML（沿用 `Invoke-ScheduledRun.ps1` 的 `TASK_PRESETS` 与 `test_scheduler_args_contract.py` 契约测试）。**午间 midday 维持不装 schtask 的既有决定**，除非人工另行授权。
3. 体检告警：`loop-health` 在前向账本长期 pending、盘后收口失败、aux 落后 N 日、holdings 与账本不一致时给出明确 warn；输出到既有报告，不新增外部通知渠道。
4. 更新 runbook：写明失败时人工排查顺序与回滚方式。

**验收**
- 契约测试通过；`check_docs` OK。
- runbook 每项都有「谁触发 / 失败怎么办 / 如何回滚」。

### M53 — 仲裁偏置与影子链结论评审（**需人工签核后才可改代码**）
**目标**：处理已知偏置：Round2 把学校优先级排在分数之前，S1 有 235 天非空池却 0 席。

**阶段 A（可直接做，只读）**
1. 复现并量化：用现有回测与 `schoolCoverage`，对「学校优先」与「分数优先」两种仲裁分别回放，输出席位分布、收益、夏普、回撤对比，写入 `plans/multi-strategy-final-board.md` 新增小节。
2. 起草 ADR（状态 `Proposed`），列出方案与风险。

**阶段 B（**必须等人工明确回复「同意改仲裁」后才可执行）**
3. 以开关形式实现，**默认保持现状（D）**；全量回测 + Y1 复验；结论按 M49 的预设标准判定。

**验收**
- 阶段 A 报告与 `Proposed` ADR 完成；未获签核时代码零改动。

## 5. 依赖与顺序

```
M48（收口，必须最先）
 ├─ M49（判定协议）──┐
 ├─ M50（真实性体检）├─ 可并行，但各自独立提交
 └─ M51（数据层）────┘
        └─ M52（运维去单点，依赖 M49/M51 的告警项）
M53 阶段 A 可与 M50 并行；阶段 B 须人工签核。
```

建议执行次序：M48 → M49 → M51 → M50 → M52 → M53(A)。

## 6. 给执行者的话术约束

- 不要写「策略有效 / 已验证 / 可上实盘」之类措辞；样本内回测只能写「回测内样本表现」，前向证据未达阈值前一律「观察中」。
- 不要新建与 `docs/STATUS.md` 重复的状态文档。
- 每个里程碑完成后停下，汇报并等待人工确认再开下一个。

## 7. 人工待决事项（执行前请回复）

1. 版本号：M48 是否采用 `v4.16.0`（minor，含新特性 tracks）？
2. M49 的各账本数值阈值：是否由执行者按既有 Y1 标准起草、再由你签核，还是你直接给定？
3. M52 是否授权装新的 schtask（午间 midday 仍默认不装）？
4. M53 阶段 B 是否预先授权，还是阶段 A 报告出来后再决定？
