# 工程账本 / Delivery ledger · 0.1.0 preview

## 环境与基线

2026-12-28 继续既有实现，Debian 13.8 / aarch64 / Python 3.13.5 / uv 0.14.0 / Git 2.47.3 / Node 24.24 / npm 11.21。非特权 UID，共享 Android 内核；未检测到 Docker，不在这里运行任意第三方项目。自动化测试使用受控样例、临时嵌入式存储和回环模型替身。另有一次经批准的独立模型请求，返回 HTTP 429，未重发，不算成功。未开通服务、创建远端仓库或发布。旧仓 `bafd0df` 含未提交改动和 6742 个被跟踪的 node_modules 条目；交付版以当前源文件为基线，在独立目录初始化 main，不继承缓存和旧历史。保留新旧工作目录，切勿互相覆盖。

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
