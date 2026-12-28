# CodeSentinel 0.1.0 容器部署 / Container deployment

适用于 CodeSentinel `0.1.0`（2026-12-28 源码树）的单机本地预览。覆盖两类镜像：用 Docker Compose
运行平台控制台，以及用宿主机 rootless Podman 提供未受信测试的离线沙箱镜像。平台容器本身不是
未受信测试沙箱，本方案也不面向公网、多用户或多机部署。

## 中文

### 明确单机信任边界

控制台没有多用户鉴权，按单操作者、单台可信 Linux 主机设计。API 只允许绑定回环地址，
`api/access.py` 校验 `Host`、`Origin` 和 `Sec-Fetch-Site`，这是访问控制的关键一层，不能放宽。
平台容器负责运行控制台、保存任务数据并提供只读项目挂载；未受信项目测试由宿主机上的
rootless Podman 在独立镜像中执行，平台镜像里没有 Podman，也不挂载任何容器运行时 socket。
项目源码、`/data`、报告和日志都按私有数据处理。

### 前置条件

- Linux 主机，Docker Engine 与 Compose v2。
- 准备一个供审计的项目目录，宿主机上的 uid `10001` 需要能读取它；容器只以只读方式挂载到 `/workspace`。
- `127.0.0.1:8765` 未被占用；冲突时用 `CODESENTINEL_API_PORT` 指定其他端口。
- 沙箱镜像由非 root 用户在宿主机上用 rootless Podman 构建。没有 Podman 或本地镜像时，未受信测试保持
  `blocked`（退出码 126），不会回退到宿主机执行。

### 最小可运行流程

```bash
cd /path/to/CodeSentinel
export CODESENTINEL_PROJECTS_DIR=/path/to/repos
docker compose build api
docker compose up -d
docker compose ps
curl -fsS http://127.0.0.1:8765/api/v1/health
```

浏览器打开 `http://127.0.0.1:8765/`，OpenAPI 页面在 `http://127.0.0.1:8765/docs`。
停止并移除容器、保留数据卷：`docker compose down`。

### 核心用法与配置

- **构建**：`Dockerfile` 分 `web`、`wheel`、`runtime` 三个阶段。`web` 按 `package-lock.json` 重建前端；
  `wheel` 调用 `scripts/build_wheel.py` 把前端产物和迁移脚本打进 wheel；`runtime` 用 `uv sync --locked`
  安装锁定依赖并安装该 wheel，以 uid/gid `10001:10001` 运行，提供回环 `/api/v1/health` 健康检查。
  构建期需要访问基础镜像仓库、npm、PyPI 和 Debian 软件源；不要把密钥放进 `--build-arg`。
  可选 `docker build --build-arg WITH_DEV_EXTRAS=1 -t codesentinel:0.1.0 .` 安装 `dev` extra，
  让 ruff/mypy 适配器可用；默认镜像里 `doctor` 的 `analyzers` 为 `warn`，总体 `degraded`。
- **网络模式**：`compose.yaml` 使用 `network_mode: host`，不发布端口。原因是 `serve` 拒绝非回环
  绑定（错误 `serve is loopback only`），而 bridge 端口映射无法到达容器内只监听回环的进程；
  放宽 `access.allowed()` 或绑定 `0.0.0.0` 都不是可接受的替代方案。
  代价（trade-off）：容器与宿主机共用网络命名空间，可访问宿主机回环上的其他服务并访问外网，
  端口由宿主机进程占用；仅支持 Linux，不支持 Docker Desktop 的 host networking 语义。
- **数据目录**：命名卷 `codesentinel-data` 挂载到 `/data`，包含 SQLite 数据库、`workspaces/`、
  `reports/` 和日志；容器内 `HOME=/data`，控制面配置可放在
  `/data/.config/codesentinel/config.yaml`。项目路径参数必须落在 `/workspace` 之内，相对路径相对
  `/workspace` 解析，越界返回 422 `outside the configured project root`。
- **可选独立 worker**：与 API 共用同一数据目录，用 `docker compose --profile worker up -d` 启动；
  停止 worker 用 `docker compose --profile worker down`。只有带 `queue: true` 提交的任务由 worker 领取。
- **模型提供商**：默认不配置提供商，可完全离线使用确定性分析。配置外部提供商意味着可能发送项目片段，
  请只在获得许可时配置；密钥写在可信配置文件的 `${VAR}` 引用里，通过自己的 env 文件或
  `docker compose run -e OPENAI_API_KEY ...` 传入，不写入镜像。
- **常用运维**：容器内检查可用 `docker compose exec api codesentinel version` 和
  `docker compose exec api codesentinel doctor --json`。修改前端或依赖后执行
  `docker compose build --no-cache api` 重新构建。

保持以下安全设置不变：非 root 用户 `10001:10001`、`read_only: true` 仅以 tmpfs 提供可写 `/tmp`、
`cap_drop: [ALL]`、`no-new-privileges:true`、无特权模式、项目目录只读挂载、日志轮转和内存/进程数限制。
`CODESENTINEL_TRUSTED_FIXTURES` 用于在进程内直接运行受信测试夹具，不属于隔离边界；本部署的镜像与
compose 都不设置它。

### 沙箱测试镜像（宿主机 rootless Podman）

未受信测试由 `src/codesentinel/sandbox/oci.py` 驱动，需要宿主机非 root 用户、离线 rootless Podman
和本地镜像 `localhost/codesentinel-test:0.1.0`。在宿主机上以普通用户构建：

```bash
podman build -t localhost/codesentinel-test:0.1.0 -f sandbox/Containerfile sandbox/
```

镜像基于 Debian slim，只安装 `python3` 与 `python3-pytest`，提供 `/usr/bin/python3`、`PATH`、
`HOME=/tmp`、`WORKDIR /tmp`，并以 `USER 65534:65534` 运行，与 `oci.py` 的 `--pull=never`、
`--network=none`、只读根、丢弃能力等参数对齐。镜像构建与冒烟测试在宿主机进行，不要用 Docker 构建它。

烟测脚本默认要求真实可用的 rootless Podman 和本地镜像：

```bash
uv sync --locked --python 3.13
.venv/bin/python -I scripts/oci_smoke.py
```

没有容器运行时的机器只能验证默认拒绝路径，该结果不能替代真实隔离测试：

```bash
.venv/bin/python -I scripts/oci_smoke.py --expect-blocked
```

已知限制：`/tmp` 为 `noexec`，从解包树加载原生扩展或执行二进制会失败；pytest 版本随发行版，
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` 下不加载第三方插件；只有精确命令
`["python3", "-m", "pytest", "-q"]` 能进入沙箱。

### 静态契约检查

```bash
.venv/bin/python -IB scripts/check_deployment.py
```

脚本只读文件，不构建镜像、不启动容器、不联网、不访问数据库或凭据。它核对 `Dockerfile` 阶段与
构建参数、`.dockerignore` 保留/排除项、`compose.yaml` 安全字段、`sandbox/Containerfile` 与
`sandbox/oci.py` 的参数一致性、应用源码里的回环与访问校验约束，以及本文档必须出现的命令和说明。
退出码 `0` 表示全部通过；改动 `oci.py` 或新增构建期文件时，需要同步更新对应契约和脚本中的输入清单。

### 常见坑与错误信息

- `serve is loopback only`：`serve --host` 不是 `127.0.0.1`、`localhost` 或 `::1`。保持回环地址。
- `403 origin_denied` 或 WebSocket 以 1008 关闭：通过局域网 IP、容器名或改写 `Host` 的反向代理访问。
  直接从 `http://127.0.0.1:8765` 打开，不要在前面加反向代理。
- `422 outside the configured project root`：请求中的 `path` 超出 `/workspace`。把项目放进
  `CODESENTINEL_PROJECTS_DIR` 指向的目录，并使用其中的相对路径。
- 未受信测试退出码 126、`killed_reason="blocked"`：缺少 Podman、未构建本地沙箱镜像、以 root 运行，
  或测试命令不是精确的 `python3 -m pytest -q`。这是默认安全路径，不是服务故障。
- `/workspace` 读取失败：宿主目录对 uid `10001` 不可读。按需在宿主机授予只读访问
  （例如 `sudo setfacl -m u:10001:rX -R /path/to/repos`），不要给写权限。
- 端口冲突：设置 `CODESENTINEL_API_PORT` 后重启；宿主网络模式下无法用 `ports` 改映射。
- `doctor` 显示 `analyzers: warn`、总体 `degraded`：可选分析器未安装；需要时用
  `WITH_DEV_EXTRAS=1` 构建。没有检查项为 `fail` 时退出码仍为 0。
- `compose.yaml` 的 `tmpfs` 短语法在本机没有用 `docker compose config` 验证。若你的 Compose
  拒绝该写法，请停止部署并核对版本与挂载选项，不要丢弃 `noexec`、`nosuid`、`nodev` 等限制。

### 禁止事项与破坏性操作

不要发布端口或监听 `0.0.0.0`；不要绕过或放宽 `Host`/`Origin`/`Sec-Fetch-Site` 校验；不要把
`CODESENTINEL_TRUSTED_FIXTURES` 写进镜像或 `compose.yaml`；不要挂载 `/var/run/docker.sock`
或 Podman/容器运行时 socket；不要启用 `privileged` 或共享 pid/ipc/uts 命名空间；不要把项目目录
挂成可写，也不要把 `$HOME` 或密钥目录挂进容器；不要把凭据传给 `--build-arg`。

破坏性警告（仅在确认数据不再需要或已有备份后手动执行，不要放入日常启动/停止流程）：
`docker compose down -v` 会删除命名卷 `codesentinel-data`，其中的 SQLite 数据库、worktree、报告和
日志都会丢失；`docker rmi codesentinel:0.1.0` 和 `podman rmi localhost/codesentinel-test:0.1.0`
分别删除本地镜像。常规停止只需 `docker compose down`，它会保留数据卷。

### 未实测项

本机没有 Docker 和 Podman，以下内容**未实测**：`docker build`（含 `npm ci`、`npm run build`、
`uv sync --locked`、wheel 构建）、`docker compose up -d` 与宿主回环 `127.0.0.1:8765` 的真实监听、
健康检查和 WebSocket、uid `10001` 读取宿主项目的权限、`podman build`/`podman run` 及
`scripts/oci_smoke.py` 的正向通过路径、实际模型提供商和容器内完整审计流程。
仓库的 GitHub Actions `images` job 定义了在 GitHub 托管 runner 上用 Docker 启动控制台，以及用
rootless Podman 构建沙箱镜像并调用 `scripts/oci_smoke.py` 的步骤；本机没有运行该 CI。

本机已执行并通过的只有：`.venv/bin/python -IB scripts/check_deployment.py` 静态检查，以及缺少
Podman 环境下的 `.venv/bin/python -I scripts/oci_smoke.py --expect-blocked`（退出码 126，
`network_isolation` 和 `killed_reason` 为 `blocked`，输入文件未改变）。

---

## English

Applies to CodeSentinel `0.1.0` (2026-12-28 source tree) as a single-host local preview. It covers two
images: the platform console run with Docker Compose, and the offline untrusted-test sandbox image built
with rootless Podman on the host. The platform container is not an untrusted-test sandbox, and this setup
is not intended for public, multi-user or multi-host deployment.

### Single-host trust boundary

The console has no multi-user authentication and assumes one operator on one trusted Linux host. The API
accepts only loopback bind hosts, and `api/access.py` checks `Host`, `Origin` and `Sec-Fetch-Site`; this is
a key access-control layer and must not be relaxed. The platform container runs the console, stores task
data and mounts a project directory read-only. Untrusted project tests run on the host under rootless
Podman in a separate image; the platform image ships no Podman and mounts no container-runtime socket.
Treat project sources, `/data`, reports and logs as private data.

### Prerequisites

- Linux host with Docker Engine and Compose v2.
- A project directory readable by uid `10001` on the host; it is mounted read-only at `/workspace`.
- `127.0.0.1:8765` free, or choose another port with `CODESENTINEL_API_PORT`.
- The sandbox image is built by a non-root user with rootless Podman on the host. Without Podman or the
  local image, untrusted tests stay `blocked` (exit code 126) and do not fall back to host execution.

### Minimal working flow

```bash
cd /path/to/CodeSentinel
export CODESENTINEL_PROJECTS_DIR=/path/to/repos
docker compose build api
docker compose up -d
docker compose ps
curl -fsS http://127.0.0.1:8765/api/v1/health
```

Open `http://127.0.0.1:8765/` for the console and `http://127.0.0.1:8765/docs` for OpenAPI. Stop and
remove the containers while keeping the data volume with `docker compose down`.

### Core usage and configuration

- **Build**: `Dockerfile` has `web`, `wheel` and `runtime` stages. `web` rebuilds the frontend from
  `package-lock.json`; `wheel` runs `scripts/build_wheel.py` to embed the web assets and migrations in a
  wheel; `runtime` installs locked dependencies with `uv sync --locked`, installs that wheel and runs as
  uid/gid `10001:10001` with a loopback `/api/v1/health` health check. The build needs network access to
  base-image registries, npm, PyPI and the Debian archive; do not pass secrets through `--build-arg`.
  Optional: `docker build --build-arg WITH_DEV_EXTRAS=1 -t codesentinel:0.1.0 .` installs the `dev` extra
  for the optional ruff/mypy adapters; otherwise `doctor` reports `analyzers: warn` and overall `degraded`.
- **Networking**: `compose.yaml` uses `network_mode: host` and publishes no ports. `serve` rejects any
  non-loopback bind host (`serve is loopback only`), and a bridge port mapping cannot reach a process that
  listens only on container loopback. Relaxing `access.allowed()` or binding `0.0.0.0` are not acceptable
  alternatives. Trade-off: the container shares the host network namespace, can reach other services on
  host loopback and the internet, and the host process owns the port. Linux only; Docker Desktop host
  networking semantics are not supported.
- **Data**: the named volume `codesentinel-data` is mounted at `/data` and holds the SQLite database,
  `workspaces/`, `reports/` and logs. `HOME=/data`, so a control-plane config may live at
  `/data/.config/codesentinel/config.yaml`. API `path` values must stay inside `/workspace`; relative
  paths resolve against `/workspace`, and anything outside returns 422 `outside the configured project root`.
- **Optional worker**: shares the same data directory; start with `docker compose --profile worker up -d`
  and stop with `docker compose --profile worker down`. Only tasks submitted with `queue: true` are
  claimed by the worker.
- **Model providers**: none are configured by default, so deterministic analysis works offline. Adding a
  provider may send project excerpts; configure one only when permitted. Keep keys as `${VAR}` references
  in a trusted config file and pass them through your own env file or
  `docker compose run -e OPENAI_API_KEY ...`; do not bake them into the image.
- **Operations**: inspect the container with `docker compose exec api codesentinel version` and
  `docker compose exec api codesentinel doctor --json`. Rebuild after frontend or dependency changes with
  `docker compose build --no-cache api`.

Keep these hardening settings unchanged: non-root `10001:10001`, `read_only: true` with only a tmpfs
`/tmp`, `cap_drop: [ALL]`, `no-new-privileges:true`, no privileged mode, read-only project mount, log
rotation and memory/process limits. `CODESENTINEL_TRUSTED_FIXTURES` selects the in-process runner for
trusted fixtures and is not an isolation boundary; neither the image nor compose sets it.

### Sandbox test image (rootless Podman on the host)

Untrusted tests are driven by `src/codesentinel/sandbox/oci.py`, which requires a non-root host user,
offline rootless Podman and the local image `localhost/codesentinel-test:0.1.0`. Build it as a regular
user on the host:

```bash
podman build -t localhost/codesentinel-test:0.1.0 -f sandbox/Containerfile sandbox/
```

The image is Debian slim with only `python3` and `python3-pytest`, provides `/usr/bin/python3`, an
explicit `PATH`, `HOME=/tmp`, `WORKDIR /tmp`, and runs as `USER 65534:65534`, matching the `oci.py`
flags such as `--pull=never`, `--network=none`, read-only root and dropped capabilities. Build and smoke
test it on the host, not with Docker.

The smoke script requires a real working rootless Podman and the local image:

```bash
uv sync --locked --python 3.13
.venv/bin/python -I scripts/oci_smoke.py
```

On a host without a container runtime, only the default-block path can be checked; it cannot replace a
real isolation test:

```bash
.venv/bin/python -I scripts/oci_smoke.py --expect-blocked
```

Known limits: `/tmp` is `noexec`, so loading native extensions or executing binaries from the extracted
tree fails; the pytest version follows the distribution and plugins are not loaded under
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`; only the exact command `["python3", "-m", "pytest", "-q"]` is
accepted.

### Static contract checks

```bash
.venv/bin/python -IB scripts/check_deployment.py
```

The script only reads files; it does not build images, start containers, use the network, touch a
database or read credentials. It checks the `Dockerfile` stages and build arguments, `.dockerignore`
inclusions and exclusions, `compose.yaml` hardening fields, consistency between `sandbox/Containerfile`
and `sandbox/oci.py`, the loopback and access gates in application source, and the required commands and
notes in this document. Exit code `0` means every check passed. When `oci.py` changes or a new build-time
input is added, update the matching contract and the input list in the script.

### Common pitfalls and errors

- `serve is loopback only`: `serve --host` is not `127.0.0.1`, `localhost` or `::1`. Keep the loopback
  address.
- `403 origin_denied` or WebSocket close code 1008: access through a LAN IP, a container name or a
  reverse proxy that rewrites `Host`. Open `http://127.0.0.1:8765` directly without such a proxy.
- `422 outside the configured project root`: the requested `path` is outside `/workspace`. Put the project
  under `CODESENTINEL_PROJECTS_DIR` and use a relative path inside it.
- Untrusted test exit code 126 with `killed_reason="blocked"`: Podman is missing, the local sandbox image
  has not been built, the caller is root, or the command is not exactly `python3 -m pytest -q`. This is
  the default safe path, not a service failure.
- Reading `/workspace` fails: the host directory is not readable by uid `10001`. Grant read-only access on
  the host (for example `sudo setfacl -m u:10001:rX -R /path/to/repos`); do not grant write access.
- Port conflict: set `CODESENTINEL_API_PORT` and restart; host networking does not use `ports` mappings.
- `doctor` reports `analyzers: warn` and overall `degraded`: optional analyzers are absent; build with
  `WITH_DEV_EXTRAS=1` when needed. The exit code stays 0 unless a check is `fail`.
- The short `tmpfs` syntax in `compose.yaml` has not been checked locally with `docker compose config`.
  If your Compose rejects it, stop and verify compatibility. Do not drop `noexec`, `nosuid` or `nodev`.

### Prohibitions and destructive operations

Do not publish ports or bind `0.0.0.0`; do not bypass or relax the `Host`/`Origin`/`Sec-Fetch-Site`
checks; do not set `CODESENTINEL_TRUSTED_FIXTURES` in the image or `compose.yaml`; do not mount
`/var/run/docker.sock` or a Podman/container-runtime socket; do not enable `privileged` mode or share
pid/ipc/uts namespaces; do not mount the project directory writable or mount `$HOME` or key directories
into the container; do not pass credentials as `--build-arg`.

Destructive warning (run manually only after confirming the data is expendable or backed up, and keep it
out of daily start/stop flows): `docker compose down -v` deletes the named volume `codesentinel-data`,
including the SQLite database, worktrees, reports and logs; `docker rmi codesentinel:0.1.0` and
`podman rmi localhost/codesentinel-test:0.1.0` delete the local images. A normal stop is
`docker compose down`, which keeps the data volume.

### Not verified

This machine has neither Docker nor Podman, so the following are **Not verified**: `docker build`
(including `npm ci`, `npm run build`, `uv sync --locked` and the wheel build), `docker compose up -d`
with a real listener on host loopback `127.0.0.1:8765`, the health check and WebSocket traffic, uid
`10001` reading a host project directory, `podman build`/`podman run` and the positive pass path of
`scripts/oci_smoke.py`, real model providers and a full audit inside the container. The repository's
GitHub Actions `images` job defines steps to start the console with Docker on a GitHub-hosted runner and
to build the sandbox image with rootless Podman and run `scripts/oci_smoke.py`; that CI has not been run
locally.

Only these ran and passed on this machine: the static check
`.venv/bin/python -IB scripts/check_deployment.py`, and
`.venv/bin/python -I scripts/oci_smoke.py --expect-blocked` on the Podman-less host (exit code 126,
`network_isolation` and `killed_reason` set to `blocked`, input files unchanged).
