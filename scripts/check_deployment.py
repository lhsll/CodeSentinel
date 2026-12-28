"""Static contract checks for the CodeSentinel container deployment files.

The script is read-only: it never builds an image, starts a container, opens a
network connection, touches a database or looks at credentials. Run it with the
project virtualenv so PyYAML (a locked runtime dependency) is importable:

    .venv/bin/python scripts/check_deployment.py

Exit code 0 means every check passed, 1 prints the failing checks. The reasoning
behind each rule is written down in docs/DEPLOYMENT.md.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - PyYAML comes from uv.lock
    print("PyYAML missing: run with .venv/bin/python scripts/check_deployment.py")
    raise SystemExit(2) from None

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
COMPOSE = ROOT / "compose.yaml"
SANDBOX_FILE = ROOT / "sandbox" / "Containerfile"
DEPLOY_DOC = ROOT / "docs" / "DEPLOYMENT.md"
OCI_SOURCE = ROOT / "src" / "codesentinel" / "sandbox" / "oci.py"
RUNNER_SOURCE = ROOT / "src" / "codesentinel" / "sandbox" / "runner.py"
APP_SOURCE = ROOT / "src" / "codesentinel" / "api" / "app.py"
ACCESS_SOURCE = ROOT / "src" / "codesentinel" / "api" / "access.py"
CONFIG_SOURCE = ROOT / "src" / "codesentinel" / "core" / "config.py"

SANDBOX_IMAGE = "localhost/codesentinel-test:0.1.0"
SANDBOX_USER = "65534:65534"
APP_UID = "10001"
LOOPBACK = "127.0.0.1"

# Everything the image build reads from the context; none of it may be ignored.
CONTEXT_REQUIRED = (
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE",
    "scripts/build_wheel.py",
    "src/codesentinel/__init__.py",
    "src/codesentinel/api/app.py",
    "src/codesentinel/migrations/versions/0001_initial_schema.py",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/index.html",
    "frontend/vite.config.ts",
    "frontend/tsconfig.json",
    "frontend/tailwind.config.js",
    "frontend/postcss.config.js",
    "frontend/src/main.tsx",
    "frontend/src/App.tsx",
    "frontend/src/index.css",
)

# Host state that must never reach the daemon: VCS data, toolchains, caches,
# rebuilt artefacts, databases, logs and private material.
CONTEXT_FORBIDDEN = (
    ".git/HEAD",
    ".venv/bin/python",
    "frontend/node_modules/react/index.js",
    "frontend/dist/index.html",
    "dist/codesentinel-0.1.0-py3-none-any.whl",
    ".coverage",
    ".mypy_cache/3.13/cache.json",
    ".ruff_cache/0.17.8/index",
    ".pytest_cache/README.md",
    "frontend/tsconfig.tsbuildinfo",
    "tests/unit/test_core.py",
    "examples/no-tests/service.py",
    "docs/PROGRESS.md",
    "compose.yaml",
    "sandbox/Containerfile",
    "Dockerfile",
    ".dockerignore",
    ".env",
    ".env.local",
    "deploy.pem",
    "tls.key",
    "codesentinel.db",
    "service.log",
    "codesentinel.yaml",
)

# Sandbox image: distro python3 lives in /usr/bin, so os.defpath and the bare
# `python3` entrypoint resolve even without an inherited PATH.
_SANDBOX_PACKAGES = ("python3", "python3-pytest")
_SANDBOX_FORBIDDEN_BINARIES = (
    "curl",
    "wget",
    "git",
    "pip",
    "python3-pip",
    "build-essential",
    "gcc",
    "nodejs",
    "npm",
    "openssh-client",
    "socat",
    "netcat-openbsd",
)


class Report:
    """Collects named check results and prints one line per check."""

    def __init__(self) -> None:
        self.failed: list[str] = []
        self.checked = 0

    def group(self, title: str) -> None:
        print(f"\n== {title} ==")

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checked += 1
        if ok:
            print(f"ok    {name}")
        else:
            self.failed.append(name)
            suffix = f": {detail}" if detail else ""
            print(f"FAIL  {name}{suffix}")
        return ok


# --------------------------------------------------------------------------- #
# Dockerfile parsing helpers
# --------------------------------------------------------------------------- #
def instructions(text: str) -> list[tuple[str, str]]:
    """Return (KEYWORD, args) pairs with backslash continuations joined."""
    logical: list[str] = []
    buffer = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if not buffer and (not line.strip() or line.lstrip().startswith("#")):
            continue
        if line.endswith("\\"):
            buffer += line[:-1].rstrip() + " "
            continue
        logical.append((buffer + line.strip()).strip())
        buffer = ""
    if buffer.strip():
        logical.append(buffer.strip())
    parsed: list[tuple[str, str]] = []
    for item in logical:
        head, _, rest = item.partition(" ")
        parsed.append((head.upper(), rest.strip()))
    return parsed


def split_stages(items: list[tuple[str, str]]) -> list[dict[str, object]]:
    stages: list[dict[str, object]] = []
    for keyword, args in items:
        if keyword == "FROM":
            match = re.search(r"\bAS\s+(\S+)\s*$", args, re.IGNORECASE)
            name = match.group(1) if match else ""
            base = re.sub(r"\s+AS\s+\S+\s*$", "", args, flags=re.IGNORECASE).strip()
            stages.append({"name": name, "base": base, "body": []})
        elif stages:
            body = stages[-1]["body"]
            assert isinstance(body, list)
            body.append((keyword, args))
    return stages


def stage_named(stages: list[dict[str, object]], name: str) -> dict[str, object] | None:
    for stage in stages:
        if stage["name"] == name:
            return stage
    return None


def body_of(stage: dict[str, object]) -> list[tuple[str, str]]:
    body = stage["body"]
    assert isinstance(body, list)
    return body


def args_joined(body: list[tuple[str, str]], *keywords: str) -> str:
    wanted = {keyword.upper() for keyword in keywords}
    return "\n".join(args for keyword, args in body if keyword in wanted)


def env_map(body: list[tuple[str, str]]) -> dict[str, str]:
    env: dict[str, str] = {}
    for keyword, args in body:
        if keyword != "ENV":
            continue
        for match in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)=("([^"]*)"|([^\s]+))', args):
            value = match.group(3) if match.group(3) is not None else match.group(4)
            env[match.group(1)] = value
    return env


def arg_defaults(items: list[tuple[str, str]]) -> dict[str, str]:
    """Defaults of every ARG declared before the first FROM."""
    defaults: dict[str, str] = {}
    for keyword, args in items:
        if keyword == "FROM":
            break
        if keyword != "ARG":
            continue
        name, _, value = args.partition("=")
        defaults[name.strip()] = value.strip()
    return defaults


# --------------------------------------------------------------------------- #
# .dockerignore matching (Docker semantics: relative to the context root, `*`
# does not cross `/`, `**` matches any depth, a matched directory excludes all
# of its children, the last matching rule wins so `!` works as an exception).
# --------------------------------------------------------------------------- #
def glob_regex(pattern: str) -> re.Pattern[str]:
    out = ["^"]
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern.startswith("**/", index):
                out.append("(?:.*/)?")
                index += 3
            elif pattern.startswith("**", index):
                out.append(".*")
                index += 2
            else:
                out.append("[^/]*")
                index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                out.append(re.escape(char))
                index += 1
            else:
                out.append("[" + pattern[index + 1 : end].replace("\\", "\\\\") + "]")
                index = end + 1
        else:
            out.append(re.escape(char))
            index += 1
    out.append("$")
    return re.compile("".join(out))


def dockerignore_rules(text: str) -> list[tuple[re.Pattern[str], bool]]:
    rules: list[tuple[re.Pattern[str], bool]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:].strip() if negated else line
        pattern = pattern.rstrip("/")
        if pattern:
            rules.append((glob_regex(pattern), negated))
    return rules


def is_ignored(path: str, rules: list[tuple[re.Pattern[str], bool]]) -> bool:
    parts = path.strip("/").split("/")
    candidates = ["/".join(parts[: index + 1]) for index in range(len(parts))]
    ignored = False
    for regex, negated in rules:
        if any(regex.match(candidate) for candidate in candidates):
            ignored = not negated
    return ignored


def check_dockerignore(report: Report) -> None:
    report.group(".dockerignore")
    rules = dockerignore_rules(DOCKERIGNORE.read_text(encoding="utf-8"))
    report.check("rules parsed", len(rules) >= 20, str(len(rules)))
    report.check("no `!` exception rules", all(not negated for _, negated in rules))
    dropped = [path for path in CONTEXT_REQUIRED if is_ignored(path, rules)]
    report.check("every Dockerfile input stays in the context", not dropped, ", ".join(dropped))
    leaked = [path for path in CONTEXT_FORBIDDEN if not is_ignored(path, rules)]
    report.check(
        "VCS, toolchains, caches, rebuildable outputs and private files stay out",
        not leaked,
        ", ".join(leaked),
    )


# --------------------------------------------------------------------------- #
# Dockerfile
# --------------------------------------------------------------------------- #
def check_dockerfile(report: Report) -> None:
    report.group("Dockerfile")
    text = DOCKERFILE.read_text(encoding="utf-8")
    items = instructions(text)
    stages = split_stages(items)
    names = [str(stage["name"]) for stage in stages]
    report.check(
        "multi-stage web, wheel, runtime", {"web", "wheel", "runtime"} <= set(names), str(names)
    )

    defaults = arg_defaults(items)
    python_image = defaults.get("PYTHON_IMAGE", "")
    node_image = defaults.get("NODE_IMAGE", "")
    uv_image = defaults.get("UV_IMAGE", "")
    report.check(
        "Python base is pinned to >= 3.12 in ARG PYTHON_IMAGE",
        bool(re.search(r"/python:3\.(?:1[2-9]|[2-9]\d)", python_image)),
        python_image,
    )
    report.check(
        "Node base pinned in ARG NODE_IMAGE", bool(re.search(r"/node:\d+", node_image)), node_image
    )
    report.check(
        "uv base pinned to a version tag", bool(re.search(r"/uv:\d+\.\d+", uv_image)), uv_image
    )
    report.check(
        "every FROM resolves an ARG (no floating literal image)",
        all(str(stage["base"]).startswith("${") for stage in stages),
        str([stage["base"] for stage in stages]),
    )

    web = stage_named(stages, "web")
    wheel = stage_named(stages, "wheel")
    runtime = stage_named(stages, "runtime")
    if web is None or wheel is None or runtime is None:
        report.check("stage bodies readable", False, "web/wheel/runtime stage missing")
        return

    web_body = body_of(web)
    web_runs = args_joined(web_body, "RUN")
    web_copy = args_joined(web_body, "COPY")
    report.check("web: FROM the Node image", str(web["base"]) == "${NODE_IMAGE}", str(web["base"]))
    report.check("web: installs from package-lock.json with npm ci", "npm ci" in web_runs)
    report.check("web: builds the Vite bundle", "npm run build" in web_runs)
    report.check("web: lockfile copied before install", "frontend/package-lock.json" in web_copy)

    wheel_body = body_of(wheel)
    wheel_runs = args_joined(wheel_body, "RUN")
    wheel_copy = args_joined(wheel_body, "COPY")
    report.check(
        "wheel: FROM the Python image", str(wheel["base"]) == "${PYTHON_IMAGE}", str(wheel["base"])
    )
    report.check(
        "wheel: builds through scripts/build_wheel.py",
        "scripts/build_wheel.py" in wheel_runs and "--output" in wheel_runs,
    )
    report.check(
        "wheel: embeds the bundle produced by the web stage",
        "--from=web" in wheel_copy and "frontend/dist" in wheel_copy,
    )
    report.check("wheel: uv copied from the pinned uv image", "--from=uv" in wheel_copy)
    report.check(
        "wheel: no apt or pip install",
        "apt-get" not in wheel_runs and "pip install" not in wheel_runs,
    )

    runtime_body = body_of(runtime)
    runtime_runs = args_joined(runtime_body, "RUN")
    runtime_copy = args_joined(runtime_body, "COPY")
    runtime_env = env_map(runtime_body)
    cmd = args_joined(runtime_body, "CMD")
    health = args_joined(runtime_body, "HEALTHCHECK")
    all_args = "\n".join(args for _, args in items)

    report.check(
        "runtime: FROM the Python image",
        str(runtime["base"]) == "${PYTHON_IMAGE}",
        str(runtime["base"]),
    )
    report.check("runtime: uv sync --locked never re-resolves", "uv sync --locked" in runtime_runs)
    report.check(
        "runtime: locked install excludes dev by default and skips the editable project",
        "--no-dev --no-install-project" in runtime_runs,
    )
    report.check("runtime: uv.lock copied into the stage", "uv.lock" in runtime_copy)
    report.check(
        "runtime: wheel installed with --no-deps from the wheel stage",
        "uv pip install" in runtime_runs
        and "--no-deps" in runtime_runs
        and "--from=wheel" in runtime_copy,
    )
    report.check(
        "runtime: git present for worktree isolation",
        "apt-get install" in runtime_runs and "git" in runtime_runs,
    )
    report.check(
        "runtime: precompiled bytecode for a read-only rootfs",
        runtime_env.get("UV_COMPILE_BYTECODE") == "1",
    )
    report.check(
        "runtime: venv first on PATH", runtime_env.get("PATH", "").startswith("/opt/venv/bin:")
    )
    report.check(
        "runtime: API host is loopback only",
        runtime_env.get("CODESENTINEL_API_HOST") == LOOPBACK,
        str(runtime_env.get("CODESENTINEL_API_HOST")),
    )
    report.check("runtime: API default port", runtime_env.get("CODESENTINEL_API_PORT") == "8765")
    report.check(
        "runtime: data dir and project root are the mount points",
        runtime_env.get("CODESENTINEL_DATA_DIR") == "/data"
        and runtime_env.get("CODESENTINEL_PROJECTS_ROOT") == "/workspace",
    )
    report.check(
        "runtime: entrypoint is codesentinel serve from the venv",
        "/opt/venv/bin/codesentinel" in cmd and "serve" in cmd,
        cmd,
    )
    report.check(
        "runtime: health probe calls /api/v1/health over loopback",
        "/api/v1/health" in health and LOOPBACK in health,
        health[:120],
    )
    report.check(
        "runtime: creates uid/gid and /data with that owner",
        "useradd" in runtime_runs and f"-o {APP_UID} -g {APP_UID}" in runtime_runs,
    )
    report.check(
        "runtime: USER is the numeric non-root identity", f"USER {APP_UID}:{APP_UID}" in text
    )
    user_index = next(
        (
            i
            for i, (keyword, args) in enumerate(runtime_body)
            if keyword == "USER" and args.strip() == f"{APP_UID}:{APP_UID}"
        ),
        -1,
    )
    report.check(
        "runtime: nothing runs as root after USER",
        user_index >= 0
        and not any(keyword == "RUN" for keyword, _ in runtime_body[user_index + 1 :]),
    )
    report.check(
        "runtime: never copies the whole context", not re.search(r"COPY\s+\.\s", runtime_copy)
    )

    # The literal is asserted absent; this script never binds a socket.
    report.check(
        "no 0.0.0.0 bind anywhere in the instructions",
        "0.0.0.0" not in all_args,  # noqa: S104
    )
    report.check(
        "no trusted-fixtures override",
        "TRUSTED_FIXTURES" not in all_args and "CODESENTINEL_TRUSTED" not in all_args,
    )
    report.check(
        "no container runtime socket",
        "docker.sock" not in all_args and "podman.sock" not in all_args,
    )
    report.check(
        "app image does not ship podman or the sandbox image",
        "podman" not in all_args.lower() and SANDBOX_IMAGE not in all_args,
    )
    report.check(
        "no secrets or credentials passed as build args",
        "--build-arg" not in all_args and "API_KEY" not in all_args,
    )


# --------------------------------------------------------------------------- #
# compose.yaml
# --------------------------------------------------------------------------- #
_CREDENTIAL_KEY = re.compile(
    r"(api[_-]?key|token|secret|passwd|password|credential)", re.IGNORECASE
)


_INTERPOLATION = re.compile(r"\$\{[^}]*\}")


def split_volume(entry: str) -> list[str]:
    """Split src:dst[:mode] without breaking ${VAR:-default} interpolation."""
    stashed: list[str] = []

    def stash(match: re.Match[str]) -> str:
        stashed.append(match.group(0))
        return f"@@{len(stashed) - 1}@@"

    parts = _INTERPOLATION.sub(stash, entry).split(":")
    return [re.sub(r"@@(\d+)@@", lambda m: stashed[int(m.group(1))], part) for part in parts]


def volume_map(service: dict[str, object]) -> dict[str, tuple[str, str]]:
    mapping: dict[str, tuple[str, str]] = {}
    entries = service.get("volumes") or []
    if not isinstance(entries, list):
        return mapping
    for entry in entries:
        if not isinstance(entry, str):
            continue
        parts = split_volume(entry)
        if len(parts) < 2:
            continue
        mapping[parts[1]] = (parts[0], parts[2] if len(parts) > 2 else "")
    return mapping


def check_compose(report: Report) -> None:
    report.group("compose.yaml")
    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        report.check("parses as a YAML mapping", False, type(document).__name__)
        return
    report.check("project name pinned", document.get("name") == "codesentinel")
    services = document.get("services")
    names = sorted(services) if isinstance(services, dict) else []
    report.check("services are exactly api and worker", names == ["api", "worker"], str(names))
    if not isinstance(services, dict):
        return
    dumped = yaml.safe_dump(document)
    top_volumes = document.get("volumes") or {}
    report.check(
        "named volume keeps a deterministic host name",
        isinstance(top_volumes, dict)
        and top_volumes.get("codesentinel-data", {}).get("name") == "codesentinel-data",
        str(top_volumes),
    )
    report.check(
        "no 0.0.0.0 in the effective configuration",
        "0.0.0.0" not in dumped,  # noqa: S104
    )
    report.check(
        "no trusted-fixtures toggle in the effective configuration",
        "TRUSTED_FIXTURES" not in dumped,
    )
    report.check("no container socket volume", "sock" not in dumped)
    report.check("no credential values or env passthrough", not _CREDENTIAL_KEY.search(dumped))

    for name in ("api", "worker"):
        service = services.get(name)
        if not isinstance(service, dict):
            report.check(f"{name}: service present", False)
            continue
        report.check(
            f"{name}: FROM image codesentinel:0.1.0",
            service.get("image") == "codesentinel:0.1.0",
            str(service.get("image")),
        )
        report.check(
            f"{name}: host networking (Linux loopback sharing)",
            service.get("network_mode") == "host",
            str(service.get("network_mode")),
        )
        report.check(
            f"{name}: no published or exposed ports",
            "ports" not in service and "expose" not in service,
        )
        report.check(f"{name}: read-only root filesystem", service.get("read_only") is True)
        report.check(
            f"{name}: all capabilities dropped",
            service.get("cap_drop") == ["ALL"],
            str(service.get("cap_drop")),
        )
        report.check(
            f"{name}: no-new-privileges set",
            "no-new-privileges:true" in (service.get("security_opt") or []),
        )
        report.check(
            f"{name}: runs as the image uid",
            service.get("user") == f"{APP_UID}:{APP_UID}",
            str(service.get("user")),
        )
        report.check(
            f"{name}: not privileged, no shared pid/ipc/uts/userns",
            not service.get("privileged")
            and not {"pid", "ipc", "uts", "userns_mode"} & set(service),
        )
        report.check(f"{name}: init process enabled", service.get("init") is True)
        report.check(
            f"{name}: restart policy",
            service.get("restart") == "unless-stopped",
            str(service.get("restart")),
        )
        report.check(
            f"{name}: memory and pid limits",
            bool(service.get("mem_limit")) and bool(service.get("pids_limit")),
        )
        report.check(f"{name}: grace period for shutdown", bool(service.get("stop_grace_period")))

        tmpfs = service.get("tmpfs") or []
        # Only compares the mount target; nothing is created here.
        scratch = [
            entry
            for entry in tmpfs
            if isinstance(entry, str) and entry.startswith("/tmp:")  # noqa: S108
        ]
        report.check(f"{name}: /tmp is a hardened tmpfs", len(scratch) == 1, str(tmpfs))
        if scratch:
            options = scratch[0].split(":", 1)[1].split(",")
            report.check(
                f"{name}: tmpfs is noexec, nosuid, nodev and world-writable sticky",
                {"noexec", "nosuid", "nodev", "mode=1777"} <= set(options),
                scratch[0],
            )

        logging_config = service.get("logging") or {}
        report.check(
            f"{name}: json-file logs are rotated (host / is small)",
            logging_config.get("driver") == "json-file"
            and "max-size" in (logging_config.get("options") or {}),
            str(logging_config),
        )

        env = service.get("environment") or {}
        report.check(
            f"{name}: API host is loopback",
            env.get("CODESENTINEL_API_HOST") == LOOPBACK,
            str(env.get("CODESENTINEL_API_HOST")),
        )
        report.check(
            f"{name}: data dir and project root",
            env.get("CODESENTINEL_DATA_DIR") == "/data"
            and env.get("CODESENTINEL_PROJECTS_ROOT") == "/workspace",
        )
        report.check(
            f"{name}: no trusted-fixtures or credential keys",
            not any("TRUSTED" in key or _CREDENTIAL_KEY.search(key) for key in env),
            str(sorted(env)),
        )

        volumes = volume_map(service)
        report.check(
            f"{name}: data volume mounted at /data",
            volumes.get("/data", ("", ""))[0] == "codesentinel-data"
            and volumes.get("/data", ("", "x"))[1] == "",
            str(volumes),
        )
        report.check(
            f"{name}: projects mounted read-only at /workspace",
            volumes.get("/workspace", ("", ""))[1] == "ro",
            str(volumes),
        )
        report.check(
            f"{name}: only /data and /workspace are mounted",
            set(volumes) == {"/data", "/workspace"},
            str(sorted(volumes)),
        )

    worker = services.get("worker") or {}
    report.check(
        "worker: opt-in profile", worker.get("profiles") == ["worker"], str(worker.get("profiles"))
    )
    report.check(
        "worker: runs the queue worker module from the venv",
        worker.get("command") == ["/opt/venv/bin/python", "-m", "codesentinel.worker"],
        str(worker.get("command")),
    )
    api = services.get("api") or {}
    report.check(
        "api: starts codesentinel serve from the venv",
        api.get("command") == ["/opt/venv/bin/codesentinel", "serve"],
        str(api.get("command")),
    )


# --------------------------------------------------------------------------- #
# sandbox/Containerfile
# --------------------------------------------------------------------------- #
def check_sandbox(report: Report) -> None:
    report.group("sandbox/Containerfile")
    text = SANDBOX_FILE.read_text(encoding="utf-8")
    items = instructions(text)
    stages = split_stages(items)
    if not report.check("single stage", len(stages) == 1, str(len(stages))):
        return
    stage = stages[0]
    body = body_of(stage)
    defaults = arg_defaults(items)
    base = defaults.get("DEBIAN_IMAGE", "")
    report.check(
        "Debian-family base: python3 lives in /usr/bin",
        bool(re.search(r"debian:(?:trixie|bookworm|stable)-slim", base)),
        base,
    )
    report.check(
        "FROM resolves that ARG", str(stage["base"]) == "${DEBIAN_IMAGE}", str(stage["base"])
    )

    labels = args_joined(body, "LABEL")
    report.check(
        "records the image tag oci.py requires",
        f'codesentinel.sandbox.image="{SANDBOX_IMAGE}"' in labels,
    )
    report.check(
        "records the forced uid", f'codesentinel.sandbox.run_as="{SANDBOX_USER}"' in labels
    )
    report.check("records network none", 'codesentinel.sandbox.network="none"' in labels)
    report.check(
        "records the bare python3 entrypoint", 'codesentinel.sandbox.entrypoint="python3"' in labels
    )

    runs = args_joined(body, "RUN")
    install = re.search(r"apt-get install -y --no-install-recommends ([^&]+)", runs)
    packages = install.group(1).split() if install else []
    report.check(
        "installs only the distro pytest stack",
        sorted(packages) == sorted(_SANDBOX_PACKAGES),
        str(packages),
    )
    report.check(
        "no network, VCS or compiler tooling baked in",
        not [pkg for pkg in packages if pkg in _SANDBOX_FORBIDDEN_BINARIES],
    )
    report.check("build asserts /usr/bin/python3 exists", "test -x /usr/bin/python3" in runs)
    report.check(
        "build asserts pytest imports under -I", "/usr/bin/python3 -I -m pytest --version" in runs
    )
    report.check("build drops apt lists in the same layer", "rm -rf /var/lib/apt/lists/*" in runs)
    report.check(
        "no pip, curl, wget or ADD from a URL",
        "pip install" not in runs
        and "curl " not in runs
        and "wget " not in runs
        and "ADD " not in runs,
    )

    env = env_map(body)
    report.check(
        "PATH lists /usr/bin and /bin",
        {"/usr/bin", "/bin"} <= set(env.get("PATH", "").split(":")),
        env.get("PATH", ""),
    )
    report.check(
        "HOME is the writable tmpfs",
        env.get("HOME") == "/tmp",  # noqa: S108
        str(env.get("HOME")),
    )
    report.check(
        "no PYTHON* startup hooks",
        not [key for key in env if key in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"}],
    )
    report.check(
        "WORKDIR /tmp matches os.chdir('/tmp')",
        args_joined(body, "WORKDIR") == "/tmp",  # noqa: S108
        args_joined(body, "WORKDIR"),
    )

    report.check("final USER is the uid oci.py forces", f"USER {SANDBOX_USER}" in text)
    last_run = max((i for i, (keyword, _) in enumerate(body) if keyword == "RUN"), default=-1)
    user_index = next(
        (
            i
            for i, (keyword, args) in enumerate(body)
            if keyword == "USER" and args.strip() == SANDBOX_USER
        ),
        -1,
    )
    report.check("no build step runs as the sandbox user after USER", 0 <= last_run < user_index)
    report.check(
        "no VOLUME, EXPOSE or HEALTHCHECK in the sandbox image",
        not {"VOLUME", "EXPOSE", "HEALTHCHECK"} & {keyword for keyword, _ in body},
    )
    report.check(
        "entrypoint is /usr/bin/python3",
        args_joined(body, "ENTRYPOINT") == '["/usr/bin/python3"]',
        args_joined(body, "ENTRYPOINT"),
    )
    report.check("default command is isolated python (-I)", '"-I"' in args_joined(body, "CMD"))
    # Docker's JSON decoder expands escapes before Python sees the -c argument.
    try:
        argv = json.loads(args_joined(body, "CMD"))
        valid_cmd = isinstance(argv, list) and len(argv) == 3 and argv[:2] == ["-I", "-c"]
        if valid_cmd:
            ast.parse(argv[2])
    except (TypeError, SyntaxError, ValueError):
        valid_cmd = False
    report.check("default Python command parses after JSON decoding", valid_cmd)


# --------------------------------------------------------------------------- #
# sandbox/oci.py contract (drift guard: if oci.py changes, re-read this file)
# --------------------------------------------------------------------------- #
_OCI_TOKENS = (
    '"podman"',
    '"--remote=false"',
    '"run"',
    '"--rm"',
    '"--pull=never"',
    '"--network=none"',
    '"--http-proxy=false"',
    '"--log-driver=none"',
    '"--read-only"',
    '"--read-only-tmpfs=false"',
    '"--user=65534:65534"',
    '"--cap-drop=ALL"',
    '"--security-opt=no-new-privileges"',
    '"--pid=private"',
    '"--ipc=private"',
    '"--pids-limit=64"',
    '"--cpus=1"',
    '"--ulimit=cpu=',
    '"--memory=',
    '"--memory-swap=',
    '"--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=',
    '"--env=HOME=/tmp"',
    '"--env=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"',
    '"--entrypoint=python3"',
    '"-i"',
    '"-I"',
    "'-p'",
    "'no:cacheprovider'",
    "os.chdir('/tmp')",
    "filter='data'",
    "execvp('python3'",
    'shutil.which("podman")',
    "os.geteuid() == 0",
    "p.allow_network",
)


def check_oci_contract(report: Report, text: str) -> None:
    report.group("sandbox/oci.py contract (drift guard)")
    missing = [token for token in _OCI_TOKENS if token not in text]
    report.check("accepted oci.py invocation is unchanged", not missing, ", ".join(missing))
    image_refs = sorted(set(re.findall(r'"(localhost/codesentinel-test:[^"]+)"', text)))
    report.check(
        "image reference matches the Containerfile label",
        image_refs == [SANDBOX_IMAGE],
        str(image_refs),
    )
    users = re.findall(r'"--user=([^"]+)"', text)
    report.check("forced uid is 65534:65534", users == [SANDBOX_USER], str(users))
    entrypoint = re.findall(r'"--entrypoint=([^"]+)"', text)
    report.check("entrypoint is the bare python3 name", entrypoint == ["python3"], str(entrypoint))
    report.check(
        "pytest runs inside the extracted tarball in /tmp, without a cache",
        "'-m','pytest'" in text and "'-B'" in text and "'no:cacheprovider'" in text,
    )
    report.check(
        "untrusted runs require a non-root caller",
        "os.geteuid() == 0" in text and 'not shutil.which("podman")' in text,
    )


# --------------------------------------------------------------------------- #
# Application source contract that justifies every decision above
# --------------------------------------------------------------------------- #
def check_source_contract(report: Report) -> None:
    report.group("application source contract (read-only)")
    app = APP_SOURCE.read_text(encoding="utf-8")
    access = ACCESS_SOURCE.read_text(encoding="utf-8")
    config = CONFIG_SOURCE.read_text(encoding="utf-8")
    runner = RUNNER_SOURCE.read_text(encoding="utf-8")
    report.check(
        "serve refuses any non-loopback bind host",
        'raise ConfigError("serve is loopback only")' in app
        and '{"127.0.0.1", "localhost", "::1"}' in app,
    )
    report.check(
        "access.allowed() pins Host to loopback and checks Origin/Sec-Fetch-Site",
        "127\\.0\\.0\\.1" in access
        and 'conn.headers.get("origin")' in access
        and "sec-fetch-site" in access,
    )
    report.check("default API host is loopback", 'api_host: str = "127.0.0.1"' in config)
    report.check(
        "CODESENTINEL_PROJECTS_ROOT still bounds API paths", "CODESENTINEL_PROJECTS_ROOT" in app
    )
    report.check("wheel serves the UI from codesentinel/web", 'parent.parent / "web"' in app)
    report.check(
        "trusted fixtures stay opt-in and root-disabled",
        "CODESENTINEL_TRUSTED_FIXTURES" in runner and "os.geteuid() != 0" in runner,
    )


# --------------------------------------------------------------------------- #
# docs/DEPLOYMENT.md
# --------------------------------------------------------------------------- #
def check_docs(report: Report) -> None:
    report.group("docs/DEPLOYMENT.md")
    text = DEPLOY_DOC.read_text(encoding="utf-8")
    required = (
        "## 中文",
        "## English",
        SANDBOX_IMAGE,
        f"podman build -t {SANDBOX_IMAGE}",
        "network_mode: host",
        LOOPBACK,
        "docker compose up -d",
        "docker compose down",
        "docker compose down -v",
        "docker rmi",
        "docker.sock",
        "CODESENTINEL_TRUSTED_FIXTURES",
        "scripts/check_deployment.py",
        "未实测",
        "Not verified",
    )
    missing = [needle for needle in required if needle not in text]
    report.check("bilingual and carries the real commands", not missing, ", ".join(missing))
    report.check(
        "documents the host-network trade-offs", "trade-off" in text.lower() or "代价" in text
    )


def main() -> int:
    report = Report()
    report.group("files")
    for path in (
        DOCKERFILE,
        DOCKERIGNORE,
        COMPOSE,
        SANDBOX_FILE,
        DEPLOY_DOC,
        OCI_SOURCE,
        RUNNER_SOURCE,
        APP_SOURCE,
        ACCESS_SOURCE,
        CONFIG_SOURCE,
    ):
        report.check(f"exists {path.relative_to(ROOT)}", path.is_file())
    if report.failed:
        print("\nRequired files are missing; nothing else was checked.")
        return 1
    check_dockerfile(report)
    check_dockerignore(report)
    check_compose(report)
    check_sandbox(report)
    check_oci_contract(report, OCI_SOURCE.read_text(encoding="utf-8"))
    check_source_contract(report)
    check_docs(report)
    print(f"\n{report.checked} checks, {len(report.failed)} failed")
    if report.failed:
        print("Failed checks:")
        for name in report.failed:
            print(f"  - {name}")
        return 1
    print("All static deployment checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
