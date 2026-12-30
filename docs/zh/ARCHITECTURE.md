# 架构说明

适用于 CodeSentinel `0.3.0` 预览版。本文对应当前 `src/` 工作树；数字为 `core/config.py` 中的源码
默认值。本文只描述通用正确性、质量、性能与兼容性分析，以及平台自身的防护。CodeSentinel **不是**
漏洞扫描器，不提供漏洞利用、攻击或外部探测能力。

## 目的与运行时形态

CodeSentinel 是本地单用户的审计与自动修复引擎：清点项目文件，运行可插拔静态分析，可选叠加模型
辅助审查，对照被引用源码验证发现，对符合条件的发现在隔离 worktree 中生成并应用补丁，可选在沙箱中
运行项目测试，独立评审每个补丁，失败回滚，最后输出 JSON 与 Markdown 报告。每个阶段都持久化，因此
任务可恢复。

| 方面 | 默认值 |
| --- | --- |
| 包 / 许可 | `codesentinel`（`src/` 布局），Apache-2.0，Python >= 3.12 |
| CLI | `codesentinel` → `codesentinel.cli.main:app` |
| HTTP API | FastAPI 应用 `codesentinel.api.app:create_app`，默认 `127.0.0.1:8765` |
| Worker | `python -m codesentinel.worker [--once] [--recover]`（单机） |
| 数据目录 | `~/.local/share/codesentinel`（`workspaces/`、`reports/`、`logs/`、`locks/`、`plugins/`、`exports/`） |
| 数据库 | 默认 SQLite `data_dir/codesentinel.db`（WAL、外键、5 秒忙等待）；PostgreSQL 通过 `database_url` + `postgres` extra |
| 组装入口 | `services.container.build_container(settings)` |

## 模块依赖图

```
frontend --HTTP / WS--> api ─┐
cli ─────────────────────────┼─> services (container, events, application services)
worker ──────────────────────┘     ├─> workflow ──> storage, discovery, analyzers, bughunter
  └─> storage (queue)              │       └─────> agents, repair, scanner
                                   ├─> reporting ──> storage / Alembic
                                   └─> plugins ────> analyzers
repair ──> agents, testing, scanner, discovery, providers, sandbox
agents ──> providers, discovery, scanner      testing ──> sandbox
bughunter / performance / quality ──> analyzers ──> scanner
discovery ──> scanner                         基础层 ──> core
```

- `core` 不依赖任何内部模块；`storage` 只依赖 `core` 与 `migrations`。
- `scanner`/`discovery` 对被分析项目只读；`analyzers` 与规则包（`bughunter`、`performance`、
  `quality`）构建在 `analyzers.rulekit` 上，`analyzers.engine` 延迟导入规则包。
- `agents` 依赖 `providers`、`core` 与扫描/发现模型，不写存储；`repair` 组合代理、测试、沙箱与
  `repair.policy` 关卡，从不修改原项目。
- `workflow` 编排阶段并通过 `storage` 持久化，不导入 `api` 或 `cli`；`services` 是唯一组装层，
  `api` 与 `cli` 只调用服务；`worker` 在租约保护下调用 `workflow.run`；`plugins` 只通过
  `PluginRegistry` 注册分析器与规则。
- `reporting/snapshots.py` 只是对已保存报告 JSON 及其所属任务的只读投影；比较不重扫项目、
  不重建报告，也不读取 worktree。

## 十五阶段状态机

`core/enums.py` 的 `Stage`，按 `STAGE_ORDER` 执行：

| # | 阶段 | 作用 |
| --- | --- | --- |
| 1 | `initialize` | 编排器根据画像、模型可用性、`max_ai_files` 与任务模式生成 `PlanOutput` |
| 2 | `project_discovery` | 有界文件清单与项目画像写入项目记录 |
| 3 | `project_understanding` | 构建导入图，运行架构代理摘要，输出 `CS-A001` 循环依赖建议 |
| 4 | `static_analysis` | 运行启用的分析器适配器；逐个统计，异常隔离 |
| 5 | `ai_audit` | 将有界高风险文件交给分析代理（AI 关闭或无模型时跳过） |
| 6 | `finding_validation` | 对照源码验证草稿，拒绝矛盾证据，初次写入 `detected` |
| 7 | `finding_deduplication` | 按指纹/相似度合并，保留更强证据，清理过期行 |
| 8 | `severity_assessment` | 按上下文调整严重度并写理由，确认已核实发现 |
| 9 | `repair_planning` | 将符合条件的已确认发现标记为 `fix_planned` |
| 10–14 | `patch_generation`、`patch_validation`、`isolated_execution`、`regression_testing`、`independent_review` | 修复轮，键为 `stage#r1`、`stage#r2`…… |
| 15 | `final_reporting` | 生成 JSON + Markdown 报告，任务置为 `completed` |

- 每个阶段返回 `StageResult(status, summary, data, error, recoverable)`；`data` 可 JSON 序列化并作为
  检查点持久化。`status` 取值：`pending`、`running`、`succeeded`、`failed`、`timeout`、
  `recoverable`、`skipped`。
- 步骤由计划决定：AI 关闭时跳过 `ai_audit`；仅当任务模式为 `audit_fix` 且启用修复时才出现修复阶段。
- 修复轮重复条件：`independent_review` 后存在 `failed`、`rejected` 或 `rolled_back` 的尝试，允许 AI
  补丁且有可用模型，且轮次 < `repair.max_attempts_per_finding`（3）。
- 重试/超时：`workflow.max_stage_retries`（1）在阶段内重试，每次受 `workflow.stage_timeout_s`
  （600）限制。超时或可恢复的存储错误使任务暂停；其他失败置为 `failed`。恢复时，已持久化为
  `running` 的阶段重置为 `pending`。

### 证据的强度与版本

静态工具崩溃、超时、返回非法诊断不再算作零问题；同轮有其他分析器成功时记录降级，若有错误且无一成功则本阶段失败。缺失的可选工具单独记作跳过。校验阶段初次写入为 `detected`，`verified` 布尔字段是发现证据的核实标记，不是修复验证状态。内置文本启发式和模型提案只作为候选，越界行仅调整展示位置。相同规则的相邻行或同一行不同列分别保留。合并依据源文件、位置、规则及相似性，胜出记录保留自己的 ID。提交后检查点前崩溃时，已写入的非空验证批次可沿用原 ID；丢失的拒绝数量以 `null` 表示。阶段之外的副作用不承诺恰好一次。

新记录在 `validation` 中保存目标文件字节数和 SHA-256。修复只接受对应版本；旧记录无摘要、证据失配或重建的副本版本不符时，需要重新审计。此检查不锁定项目依赖、其他文件和测试环境。主循环通过 `asyncio.wait_for` 设置协作式超时，同步阻塞调用另有工具级时限，不应视作全局硬实时截止。

## 八个角色加主控

`OrchestratorAgent` 是确定性的主控（`uses_model=false`）：规划阶段、挑选 AI 目标文件、合并发现、
按严重度/非测试/非架构且不超过 `repair.max_findings_per_run` 选择修复集合。其余八个角色：

| 角色（`AgentSpec.name`） | 模型 | 输入 → 输出 |
| --- | --- | --- |
| `architecture` | 可选 | `ArchitectureInput`（计数、循环、分层、枢纽）→ 风险/优势/建议 |
| `bug_hunter`、`compatibility`、`performance`、`quality` | 可选 | `AnalysisInput`（有界文件块 + 既有发现）→ 发现（`AI-BUG`、`AI-COMPAT`、`AI-PERF`、`AI-QUAL`） |
| `repair` | 生成模型补丁时需要 | `RepairInput`（发现摘要、文件内容、此前尝试）→ 统一 diff |
| `review` | 可选 | `ReviewInput`（发现、diff、前后文本、测试状态）→ `approve`/`reject` 与理由；确定性检查总是执行且不可被模型推翻 |
| `test` | 无 | `TestInput`（工作目录、命令、超时）→ `TestOutput`（状态、计数、输出节选）；只能经受沙箱闸门运行 |

代理校验输入、施加超时与重试、按 Pydantic 模式校验 JSON 输出；失败时降级为 `failed` 的
`AgentResult` 与占位输出，而不是让工作流崩溃。模型输出始终只是提案：会重新对照源码、补丁关卡、
测试与评审校验。

## 队列、租约与 worker

- `audit_tasks` 行同时充当队列项。`AuditService.create(queue=True)` 写入
  `config_json={"queued": true}` 且不启动后台执行；API `POST /api/v1/audits` 接受 `start` 与
  `queue`；CLI 直接同步执行。
- worker 轮询共享数据库，取最早的 `status=pending` 且 `queued=true` 的任务（带 `--recover` 时还
  包括没有存活租约的 `running` 任务），以观察到的状态作为前置条件调用 `WorkflowEngine.run`；竞争
  失败抛 `ConflictError` 后跳过。轮询间隔 1 秒；`SIGINT`/`SIGTERM` 协作退出；`--once` 处理一个任务
  即退出。
- `WorkflowEngine.run` 在整个运行期间对 `data_dir/locks/<sha256(task_id)>` 持有非阻塞 `flock`
  （`core/leases.py`）。进程死亡时内核自动释放，因此陈旧的 `running` 标志不会阻止恢复。仅支持
  单机：租约、worktree 与报告都是本地路径。
- 执行语义是任务级“至少一次”而非“恰好一次”：阶段中途崩溃留下的 `running` 状态在
  `resume=True` 时重置；处理器在创建新行或 worktree 前会检查已有状态。
- API 服务与 CLI 也可在进程内直接运行任务，同样受租约与持久化状态约束。

## 持久化

ORM 表（`storage/models.py`）：`projects`、`audit_tasks`、`workflow_executions`（阶段状态与检查
点）、`agent_executions`、`findings`、`finding_history`、`repair_attempts`
（`UNIQUE(finding_id, attempt_no)`）、`patches`、`test_executions`、`audit_reports`、
`model_providers`（仅非敏感元数据）、`system_config`（`override:<section>.<field>`）、`event_log`。
ID 形如 `<前缀>_<Unix 秒>_<8 位十六进制>`。

模式由打包在 `codesentinel.migrations` 中的 Alembic 版本管理；启动时 `Database.create_all()`
升级到 head，对结构匹配冻结初始版本的未版本化旧库打基线标记，不兼容则拒绝。写入使用短会话；
Git、模型调用、文件写入与 SQL 提交不构成同一事务。

发现状态遵循 `FINDING_TRANSITIONS`（`detected → confirmed → fix_planned → fixed → verified`，另有
`failed`、`unresolved`、`suppressed` 分支），每次变更追加 `finding_history`。修复尝试推进为
`patch_generated → applied → executed → tests_passed → succeeded | rejected | rolled_back | failed`。
事件经脱敏后写入环形缓冲与 `event_log`，并通过 WebSocket 推送；数据库是权威来源，推送只是唤醒。

### 报告快照与比较

`ReportService.compare` 与 `summary_export` 通过 `ReportRepository.snapshots` 用一条 SELECT 一次读入
两份已保存快照：把 `audit_reports` 与 `audit_tasks` 联结，取报告 ID、任务 ID、项目 ID、任务状态与
`content_json`。不重扫、不重建，也不读取工作区。`by_task=True`（CLI）按任务 ID 查找；HTTP 与 Web
面板按报告 ID 查找。缺失的报告不会按需生成；按任务查找遇到同一任务有多份报告时直接拒绝。

`reporting/snapshots.py::Snapshot` 只投影报告身份（`report_id`、`task_id`、内嵌的
`task.id`/`task.status`、`project.id`、`tool.version`）、`summary.total_findings`、
`summary.degraded`、`findings[]`（`id`、`rule_id`、`category`、`location.path`、`line`、`column`、
`severity`、`status`、`verified`、`title`）与 `analyzers[]`（`name`、`ran`）。名称必须为非空字符串，
计数为非负严格整数，`line` 为 ≥ 1 的严格整数，`column` 为 ≥ 0 的严格整数或 null，`verified` 为严格
布尔。校验会拒绝任务 ID 不一致、总数与发现条数不符、发现 ID 重复、身份与存储的报告/任务/项目
不符，以及任一方状态不是 `completed`；错误只输出固定消息，不回显报告内容。两边必须是同一项目、
两个不同任务的 `completed` 快照；工具版本可以不同。

发现按精确元组 `(rule_id, category, path, line, column)` 匹配；null 列与 0 列不同，同一快照内键
重复会报冲突。`added` 表示只在目标中出现，`removed` 表示只在基线中出现，`changed` 表示 severity、
status 或证据布尔 `verified` 有差异，`unchanged` 表示三者都相同；`title` 不参与比较。因此位置移
动表现为一条移除加一条新增，移除不是修复证明。排序依次为类型（`added`、`changed`、`removed`、
`unchanged`）、严重度、路径、行号、列号（null 记为 -1）、规则 ID、类别。警告是由元数据生成的固定
字符串：始终有精确位置与移动提示，另有报告降级、工具版本不同、实际运行分析器集合不同，以及存在
跳过的分析器或分析器清单为空。

`counts`（added、changed、removed、unchanged）与 `added_by_severity`（固定 P0–P4 键）始终覆盖整个
比较；`kind`、`page`、`page_size`（1–100）只切片 `items`、`total` 与 `pages`。`exceeds_threshold`
检查 `added_by_severity` 中是否有严重度排序不高于阈值的项，因此 CLI `--fail-on-new` 能看到整个比较
里的每一条新增观察，包括未确认或模型提议的候选，不受过滤与分页影响；仅有严重度变化属于 `changed`，
绝不计为新增。退出码 3 只是门禁信号，不是合格认证。

`Snapshot.counts_only()` 按固定键新建对象：`total_findings`、`by_severity`（P0–P4）、`by_status`
（全部 `FindingStatus` 值）、`evidence_matched`（`verified` 为真的条数）、`degraded_reports`（0 或 1）、
`analyzers_run` 与 `analyzers_skipped`。键来自枚举而非报告字符串，对象中不含代码、路径、发现 ID、
标题、任务 ID 或报告 ID。它只描述单份已完结快照，绝不按需生成报告。`evidence_matched` 是证据标记，
不是修复验证。`ReportService.export` 新增 `format=summary`，媒体类型 `application/json`，文件名固定
`codesentinel-summary.json`；CLI `report -f summary` 打印同一对象，带 `-o` 时只新建文件。比较与摘要
读取都是只读的；比较条目（发现 ID、标题、路径、规则 ID、状态、严重度）仍属私密报告数据。错误约定：
报告缺失为 404；同一任务、跨项目、未完结、快照不一致或有歧义、按任务遇到多份报告为 409；非法
kind、分页或标识为 422。

## 扩展契约

- **阶段模块。** `StageHandlers` 组合 `EvidenceSteps(AnalysisSteps)`、`ExecutionSteps` 与
  `ReviewSteps`，把 `handle(stage, key)` 分发到 `StageBase` 上的 `_stage_<stage.value>`。阶段键为
  `<stage>` 或 `<stage>#r<n>`。拆分文件必须保留 `StageResult`、检查点 JSON 与失败分类；公开契约
  只有 `WorkflowEngine.run/resume`、持久化状态与服务方法。
- **分析器。** 继承 `AnalyzerAdapter`（唯一 `name`、`tool`、`languages`、`requires_binary`、
  `optional`、`analyze(ctx) -> list[FindingDraft]`）；不得修改项目；异常被记入
  `AnalyzerStats.error`。内置：`rules`（`bughunter` 含字面量、`performance`、`quality` 规则包）、
  可选 `ruff`、可选 `mypy`。
- **规则。** `Rule` 子类依据 `RuleMeta`（ID `CS-B…/CS-L…/CS-Q…/CS-P…`、类别、严重度、语言、置信
  度、验证方式、标签）产出 `RuleHit`。模式匹配片段不再匹配时降为未核实。确定性单文件修复在
  `repair.strategies.STRATEGIES` 按规则 ID 登记。工作流首轮尝试规则；重新发起按需修复时，可在
  本次调用的第一轮再试规则，按发现累计的次数上限不重置。
- **已验证补丁交接。** 两条路径通过 `repair.receipt` 记录本次尝试 ID、补丁 UTF-8 摘要和源文件摘要。
  `RepairService` 通过 `services.handoff` 核对已完成任务、获批的单文件改动以及对应的基线与回归记录。
  未测试的修复不提供已验证下载。交接仅读取证据，不为旧记录补发收据。此检查依赖可信本地数据库，
  不是数字签名，也不核实当前工作区内容。
- **修复策略。** `repair/policy.py` 集中实现 `eligible`（普通相对源码路径、扩展名白名单、非测试、
  非 `setup.py`/`build.rs`）、`patch_allowed`（单文件 `---/+++` diff、仅合法 hunk 行、行数不超限、
  无 NUL、脱敏稳定、不超过 256 000 字符）与 `compare_tests`。补丁只在分离的 Git worktree 或影子
  副本（≤ 300 MiB）内应用，被拒绝或失败时回滚。
- **模型提供方。** 实现 `ModelProvider.complete()`，失败抛 `ProviderError` 子类；`ProviderRouter`
  负责按角色路由、单提供方重试、回退与 3 次失败 / 60 秒熔断。API key 来自环境展开，不入库。
- **插件。** `plugins.dirs` 与 `data_dir/plugins` 下含 `plugin.py` 的直接子目录，以及入口点组
  `codesentinel.plugins`。`register(registry)` 可调用 `register_analyzer` 或 `register_rule`（规则
  包 `plugin:<name>`）；加载失败被记录并脱敏。插件在进程内以服务用户权限运行，没有插件沙箱。

## 接口

- **CLI：** `init`、`scan`、`audit`、`fix`、`repairs`、`patch`、`test`、`report`、`compare`、`status`、`resume`、
  `config get|set`、`doctor`、`serve`、`version`；全局 `--json`、`--config`、`--data-dir`、
  `--verbose`。
- **API 基路径 `/api/v1`：** `health`、`doctor`、`config`、`providers`、`plugins`、`projects`、
  `audits`（`/resume`、`/findings`、`/agents`、`/workflow`、`/report`、`/events`）、`findings`
  （`/suppress`、`/repair`）、`repairs`（`?brief=1`、`/{repair_id}/patch?sha256=…`）、`reports`（`/{report_id}/compare`、
  `/export?format=summary`）、`events`、WebSocket
  `/api/v1/ws/tasks/{task_id}`，以及 `/docs`、`/api/v1/openapi.json`。错误包体：
  `{"error": {"code", "message", "details"}}`。
- **输出文件：** 报告写入 `data_dir/reports/<task_id>.json|.md`，沙箱审计日志写入
  `data_dir/logs/sandbox_audit.jsonl`，worktree 位于 `data_dir/workspaces/`。比较与 `summary`
  导出不重建报告、不更改审计记录。应用启动仍会按需初始化目录与迁移数据库；
  `report -f summary -o FILE` 要求指定新的文件。

## 平台防护与限制

- **回环同源控制台。** `serve` 拒绝除回环以外的绑定地址。每个 HTTP 请求与 WebSocket 都校验
  `Host` 必须为 `localhost`/`127.0.0.1`/`[::1]`/`testserver`，`Origin`（若携带）必须与 Host 一致，
  `Sec-Fetch-Site` 不得为 `cross-site`/`same-site`，否则返回 403 `origin_denied`（WebSocket 关闭
  1008）。响应附加 CSP（`/docs` 除外）、`X-Frame-Options: DENY`、`nosniff`、`no-referrer`、`Cache-Control:
  no-store`。API 传入的项目/审计路径必须位于 `CODESENTINEL_PROJECTS_ROOT`（默认 `.`）之内。没有
  多用户认证，这是单操作者本地权限模型。
- **默认阻止测试。** 未受信执行走 `sandbox/oci.py`：离线 rootless Podman 与预置本地 pytest 镜像，
  无网络、只读根、移除能力、非 root uid、输入归档有界（跳过 `.env*`、`*.pem`、`*.key`、符号链
  接）并限制输出。仅当命令恰为 `["python3", "-m", "pytest", "-q"]` 且不允许网络时才运行。任一
  前提不满足（无 Podman、root 用户、请求网络、其他命令）返回退出码 126、`killed_reason="blocked"`，
  测试状态为 `error`，绝不记为 `passed`。
- **受信测试专用模式。** 非 root 用户设置 `CODESENTINEL_TRUSTED_FIXTURES=1` 才改用进程内受限
  运行器（CPU/内存/文件/描述符限制、环境白名单、拒绝类凭据环境变量与受保护工作目录、网络命名
  空间或代理黑洞）。它明确不是隔离边界，`doctor` 也会提示。内置测试走闸门；插件和宿主工具以当前用户权限运行，不受测试沙箱约束。
- **脱敏与来源。** 配置密钥与模式匹配在日志、事件、错误与报告中脱敏；模型提案带
  `model_proposed` 标记、重新对照源码校验，且永不提升严重度。提示词把项目文本包在不可信数据
  分隔块中。
- **边界值。** 清单 5 000 文件 / 单文件 1 MB；AI 12 个文件、每个 16 000 字符、60 条既有发现；
  修复 3 轮、每次 5 个发现、`P3` 及以上、200 改动行；影子副本 300 MiB；沙箱 180 CPU 秒、
  1024 MB、单文件 128 MB、300 秒、输出 200 000 字节。
- **已知限制。** AST 深度以 Python 为主；导入图为静态分析；测试输出解析为启发式；SQLite 与单机
  并发；至少一次恢复语义；插件与受信测试运行器不受沙箱约束。真实模型推理、数据库恢复和容器隔离
  需要按 [发布检查单](../RELEASE_CHECKLIST.md) 分别验收。CI 结果只适用于对应的提交。
