# 工程账本 / Delivery ledger · 0.1.0 preview

## 环境与基线

2026-12-28 继续既有实现，Debian 13.8 / aarch64 / Python 3.13.5 / uv 0.14.0 / Git 2.47.3 / Node 24.24 / npm 11.21。非特权 UID，共享 Android 内核；未检测到 Docker，不在这里运行任意第三方项目。自动化测试使用受控样例、临时嵌入式存储和回环模型替身。首次独立模型请求返回 HTTP 429，未重发；补充验收见下文。早期草稿 `bafd0df` 含未提交改动和 6742 个被跟踪的 node_modules 条目；交付版在独立目录初始化 main，不继承缓存和旧历史。以 [GitHub 主仓](https://github.com/lhsll/CodeSentinel) 为源码基准；仓库公开不代表已部署服务或签发正式版本。

## 每阶段门槛

每项均查目录/依赖方向、输入信任边界、定向回归、修缺复测、文档同步、Git 交付物。先前的阶段输出不能代替在同一候选版重验。历史没有逐关证据的项目不追认。以下是任务与复验入口，不是通过声明。

| 阶段 | 具体工作 | 可验证产物 / 复验入口 |
| --- | --- | --- |
| 0 | 新 main、Apache-2.0、Python 包、锁依赖、最小 CLI | `uv sync --locked --extra dev --extra treesitter`；`pytest tests/unit/test_core.py` |
| 1 | 有界遍历、语言与构建清单、架构图 | `tests/unit/test_discovery.py`、`examples/multilang` |
| 2 | 正确性、边界、质量、性能、证据合并与排序 | `tests/unit/test_rules.py`、`test_pipeline.py`、`tests/regression` |
| 3 | 分工、路由、超时、结构化输出、十五阶段 | `tests/unit/test_agents.py`、`test_providers.py`、`test_workflow.py` |
| 4 | 单文件范围、生成差异、Git 隔离、独立审查 | `tests/unit/test_repair*.py`、`tests/regression/test_*contract.py` |
| 5 | 测试结果约束、回滚、断点、迁移 | `tests/fault`、`tests/unit/test_sandbox.py`、`test_storage_reporting.py` |
| 6 | 共享服务、命令和 JSON | `tests/integration/test_cli.py` |
| 7 | REST、事件流、Worker 领取与本地访问策略 | `tests/integration/test_api.py`、`tests/regression` |
| 8 | 八个页面、移动布局、离线反馈、TS 构建 | `frontend` 中 `npm ci`、Vitest、`npm run build` |
| 9 | 分支覆盖率、故障场景、浏览器、权限与资源 | `tests/security`、`tests/fault`、`tests/integration/test_e2e_ai.py`；真实浏览器另记 |
| 10 | 文档、打包、干净安装、容器与 CI | `docs/RELEASE_CHECKLIST.md`、Actions、构建制品与校验文件 |

## 本轮工作顺序

先隔离旧仓和缓存、锁依赖；重放回归并修复；统一范围与测试判定；拆大文件、支持独立 Worker；构建复验、导出。只交付普通软件正确性/性能/维护性分析及平台自身的防护；不交付自动漏洞发现、利用测试或外部目标探测。原安全分析角色换为兼容性分析，API 过滤/报告脱敏用相同强度的普通缺陷样例核验。旧版专属用例不计入此版覆盖率。

## 首轮风险与处理

- 测试中断、跳过、用例数下降、仅改善失败数：必须和 Verified 分开。差异先验证范围再应用，失败清理；不替换原工作区。
- 旧版代理环境变量不能隔离网络。无强沙箱时默认阻止动态执行；受信开发测试是独立模式，不证明不可信项目可运行。
- 模型仅提供提案；测试 HTTP 替身不是线上验收。文本可能带有私密信息，脱敏不是保密保证。禁止把任意项目里的配置当控制面配置加载。
- Git、模型调用与文件变更不能和 SQL 形成全局事务；跨机并发、突然断电、长任务与大库需额外验收。
- 公开多用户部署、真实 PostgreSQL/容器/托管 CI、真实模型与平台隔离是独立门槛；没有实测结果就保留为未验项。

## 可复验的阶段交付物 · 2026-12-28

以下是 `f8ccd095ff8ed96a8239746ceb4a09171c0b7405` 从干净 Git 快照和本地依赖缓存得到的**本机**结果。不是托管 CI，不是每个历史提交各跑一次。后续补入前端第三方声明与打包检查；安装验收须对交付 wheel 单独核实，不能套用旧包哈希。

| 阶段 | 证据与结论 |
| --- | --- |
| 0 | `d3c3ed6` 独立 main，Python 和 npm 锁、Apache-2.0；CI 定义见 `f8ccd09`。两个全新环境完成锁定安装。旧目录不发布。 |
| 1 | `scripts/discovery_smoke.py` 在两个环境一致：识别自身 Python、TypeScript 等清单，静态图 224 模块 / 884 边；6 种语言各一个调用点；5100 个文件截到 5000 并告警。不是六种语言同等深度的缺陷分析。 |
| 2 | `0f06407`、`5236129`、`c9048b9`：37 正确性、6 性能、9 质量规则。合成样本中 Python 证据确认，TS / JS 两个文本命中保持候选。 |
| 3 | `57b1808`、`a2ef951`：结构化输出、角色隔离和可恢复编排。模型路由回归首次 14 失败，修正显式空列表、熔断和错误回包后扩到 31 条全过；仅网络替身。 |
| 4 | `2563913`、`85e21f2`：5 种规则修改，Git 工作树与副本，拒绝旧版本。样例 cart 修复 1 条、审查批准；原始 Git 状态与文件摘要相同。 |
| 5 | 受控失败回滚、无测试保护、测试结果恶化、存储异常、检查点等回归。强制子进程退出 72，常规 worker 跳过，显式恢复保留执行和发现 ID。无容器环境拒绝执行 126。 |
| 6–7 | CLI、FastAPI、WS、状态、报告共用服务；安装包示例验证 CLI 和浏览器同一任务。`33aee6b` 修复报告快照和命令退出；`54d5c52` 限定诊断出站。 |
| 8 | `cb1aaee`、`cb97fbd`：TypeScript、Vite 构建成功，Vitest 58，Chromium 桌面与窄屏固定数据 68 项；另测安装后端的全部 8 页。 |
| 9 | 3.12.16 和 3.13.5 各 633 通过，零失败/跳过；单元 206、集成 24、回归 388、故障 8、平台保护 7。各一条 Starlette TestClient 的 httpx 弃用警告。Ruff、格式、mypy 均通过。 |
| 10 | 部署静态契约 139 项通过，构建与浏览器联调通过，尚未运行镜像或托管流水线。见 [发布验收](RELEASE_CHECKLIST.md)。**禁止将本表解释为已正式发布。** |

Python 语句与分支合并覆盖：全包 11497/12973（88.623%），`core` 1010/1033（97.773%），`repair` 1057/1083（97.599%）。该指标不涵盖前端或被审计项目。`mypy` 为项目配置，非 strict。pytest 的一条弃用提示保留，不屏蔽；后续需在依赖兼容矩阵内单独验证 HTTP 测试客户端迁移。

## 补充验收 · `fd7dae0`

- 交付 wheel `fe354051f0d61f22f360c0683cff30834eb3dd1ee68d237b9dee25270f88476d`（附带前端及声明）在两套新环境通过依赖一致性和 Worker 恢复检查。受信 `cart` 样例在安装版经过 15 个阶段记录、47 个不同 WebSocket 事件 ID；原测试由 1/2 变为 2/2，原件不变。模型阶段跳过。
- 另获一次授权的质量 Agent 调用采用两行合成 Python 输入，通过临时传输转接，返回 `summary` 和空的 `findings`，结构化校验通过、未降级。单次 3090 ms，不是性能基准。未验证直连、多角色实模或 AI 修复。临时通道不是发布组件。
- 上述覆盖率以 coverage.py 列入的 125 个文件为准。未单列动态加载的初始 Alembic 迁移；即便把它的 116 条语句全按未命中计算，全包为 87.837%。
- 云端测试请按提交查阅 [GitHub Actions](https://github.com/lhsll/CodeSentinel/actions/workflows/ci.yml)，不要把历史验收当作当前分支的实时结果。

## English summary

At `f8ccd09`, two fresh Linux ARM64 environments passed the same 633 Python tests, with one third-party deprecation warning each. The combined statement and branch gates were 88.623%, 97.773% and 97.599% for package/core/repair. Vitest: 58. Fixture browser checks: 68. Separately, a clean installation completed the eight-page API/CLI/WS repair scenario on a trusted sample. No inference from local tests to hosted CI, real inference, arbitrary project isolation or production PostgreSQL. A packaging-only follow-up adds third-party notices. See the release checklist for the open items.
