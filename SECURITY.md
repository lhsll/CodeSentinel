# Security Policy / 安全政策

CodeSentinel is a local, single-user developer tool in `0.2.0` preview. This policy covers the
security of the platform itself: its execution boundary, local service, data handling, and secret
redaction. It is not a vulnerability disclosure programme for the code that CodeSentinel analyses.

CodeSentinel 目前是 `0.2.0` 预览版的本地单用户开发工具。本政策针对平台自身的安全边界：执行隔离、
本地服务、数据处理与密钥脱敏；不是针对“被分析项目代码”的漏洞披露计划。

## Supported versions / 支持版本

| Version | Status | Security fixes |
| --- | --- | --- |
| 0.2.0 preview (current line) | In development | Best effort on the current line only |
| Any older build or fork | Unsupported | None |

`0.2.0` 仍在开发中，仅当前版本线接受安全修复，按尽力而为处理；更早的构建或分支不受支持。

## Scope / 范围

The project is **not a vulnerability scanner**. Findings it produces are general correctness,
quality, performance, and compatibility signals and must not be treated as a security assessment
of the analysed project.

CodeSentinel 不是漏洞扫描器。它输出的是通用正确性、质量、性能与兼容性信号，不构成对被分析项目的
安全评估。

In scope — defects in CodeSentinel itself that weaken its own safeguards, for example:

- escapes from the sandbox policy (working-directory refusal, sanitised environment, refusal to
  pass credential-like variables, resource limits, timeout handling, network-isolation bypass);
- a patch, report path, worktree, or plugin path escaping its intended directory;
- leakage of configured secrets or credentials through logs, events, API responses, reports, or
  error messages, or a failure of the redaction layer that exposes them;
- bypassing patch scope checks so that an automatic repair modifies files, tests, or the original
  project working tree outside the isolated worktree;
- a model response being able to trigger an action outside its role (for example executing a build
  script during an audit, or changing configuration);
- a bug in the local API, CLI, or storage layer that lets an unprivileged local process or a
  crafted request corrupt data or gain code execution.

属于范围：平台自身防护被削弱的缺陷，例如沙箱策略绕过、路径逃逸、密钥经日志/报告/事件泄露、破坏隔离
worktree 的补丁作用域绕过、模型输出越权触发动作、本地 API/CLI/存储导致的数据破坏或代码执行。

Out of scope:

- findings, false positives, or missed findings on the projects you scan;
- vulnerabilities in third-party tools or services (ruff, mypy, git, model providers, PostgreSQL);
  report those upstream;
- using CodeSentinel against systems or projects you do not own or lack permission to test;
- the documented fact that the built-in server has no authentication and is meant to bind to
  loopback (`127.0.0.1` by default). Exposing it to a network without an authenticating proxy is a
  deployment mistake, though bypasses of its documented limits remain in scope;
- requests for exploit capability, attack automation, or vulnerability-research features.

不属于范围：被扫描项目上的发现与漏报；ruff、mypy、git、模型服务、PostgreSQL 等第三方的问题；对未
授权目标的探测；内置服务按设计不带认证、默认只监听回环地址，把它直接暴露到网络属于部署错误（但
绕过文档化限制的问题仍属范围）；任何漏洞利用或攻击自动化功能请求。

## Reporting privately / 私下报告

**Do not open a public issue, pull request, or discussion containing vulnerability details.**

请勿在公开 issue、PR 或讨论中发布漏洞细节。

1. If the repository has **GitHub Private vulnerability reporting** enabled, use the repository's
   Security tab ("Report a vulnerability"). This is the preferred private channel.
2. If private vulnerability reporting is not enabled (GitHub normally shows no private report
   option in that case), do not publish details. Ask the maintainers through the public channels
   listed on the repository or their GitHub profiles to enable GitHub Private vulnerability
   reporting or arrange a private channel, and wait for confirmation before sharing specifics.
3. No email address, security team, bug bounty, or response-time commitment is stated here; none
   should be assumed unless published by the maintainers in the repository.

1. 若仓库已开启 **GitHub Private vulnerability reporting（私密漏洞报告）**，请通过仓库 Security
   页面的“Report a vulnerability”提交，这是首选的私密渠道。
2. 若尚未开启（GitHub 通常就不会显示该私密入口），请不要公开细节；通过仓库或维护者 GitHub
   资料页上的公开渠道请维护者开启 GitHub 私密漏洞报告或另行安排私密渠道，得到确认后再发送具体信息。
3. 本文不提供邮箱、安全团队、漏洞赏金或响应时限承诺；除非维护者在仓库中另行公布，否则不应假定
   存在这些渠道或承诺。

When a private channel is available, include:

- affected version or commit, component (CLI, API, sandbox, repair, storage, plugin loader, …) and
  environment;
- impact and the precondition an attacker needs (local user, crafted project, crafted request);
- minimal reproduction against your own instance, with secrets, personal data, and third-party
  code removed;
- relevant logs or traces with tokens redacted;
- whether you intend to publish, and any disclosure timing you prefer.

Good-faith testing is expected to stay on your own deployment, avoid privacy violations and data
destruction, and not disrupt other users or services.

善意测试请限于你自己的部署，不侵犯隐私、不破坏数据，也不影响其他用户或服务。

## Handling / 处理方式

Maintainers will triage reports on a best-effort basis, may ask for clarification through the same
private channel, and will coordinate a fix and disclosure with the reporter. There is no guaranteed
timeline, and this project does not operate a paid bounty programme.

维护者按尽力而为的原则处理报告，可能通过同一私密渠道询问细节，并与报告者协调修复与公开时间。没有
时限保证，本项目不设付费赏金。

## Hardening notes for operators / 使用者的加固要点

- Keep `api_host` on loopback; there is no built-in authentication.
- Run the server with a dedicated OS user and a data directory that contains only CodeSentinel data.
- Treat scanned repositories and their configuration as untrusted input; never load a scanned
  project's `codesentinel.yaml` as your control-plane configuration.
- Do not run project test commands outside the platform's isolated execution path.
- Plugins execute in-process with the full privileges of the server user; only install plugins you
  trust.

- 保持 `api_host` 为回环地址；服务没有内置认证。
- 用专用系统用户运行，数据目录只存放 CodeSentinel 自身数据。
- 把被扫描仓库及其配置视为不可信输入，不要把其中的 `codesentinel.yaml` 当作控制面配置加载。
- 不要绕过平台的隔离执行路径去运行项目测试命令。
- 插件在进程内以服务用户的完整权限运行，只安装你信任的插件。
