# 引擎进程管理（③-2 Task 2）：spawn/探活/停止 + 所有权账本 + GPU 尽力读取。
# 红线（计划 R2）：AF 只对「账本 PID 且端口归属一致」的自有引擎发信号；
# 探针 fail-visible（IF platform/probe.py 教训：吞异常会把在跑引擎误报 stopped）。
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import config, docker_spec


class EngineOpError(Exception):
    """带 HTTP 错误码契约的管理错误（server 层映射为响应封套）。
    code/http 为类属性缺省；调用点可用 EngineOpError(msg, code=..., http=...) 覆写。"""

    code = "engine_op_failed"
    http = 500

    def __init__(self, detail: str, *, code: str | None = None,
                 http: int | None = None, **extra):
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if http is not None:
            self.http = http
        self.extra = extra


class ForeignPort(EngineOpError):
    code = "engine_port_foreign"
    http = 409


class StartFailed(EngineOpError):
    code = "engine_start_failed"
    http = 502


class ProbeError(EngineOpError):
    code = "probe_failed"
    http = 500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- 探针 ----------

def pid_alive(pid: int) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # EPERM = 进程存在、属他人


def port_owner(port: int, host: str = "127.0.0.1") -> int | None:
    """端口→PID。macOS 用 lsof，Linux 用 fuser；工具失败抛 ProbeError（fail-visible），
    不吞成 None——否则在跑引擎会被误报 stopped。"""
    import shutil
    if shutil.which("lsof"):
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                                 capture_output=True, text=True, timeout=5)
        except subprocess.SubprocessError as exc:
            raise ProbeError(f"lsof 失败: {exc}") from exc
        pids = [int(x) for x in out.stdout.split()]
        return pids[0] if pids else None
    if shutil.which("fuser"):
        try:
            out = subprocess.run(["fuser", f"{port}/tcp"],
                                 capture_output=True, text=True, timeout=5)
        except subprocess.SubprocessError as exc:
            raise ProbeError(f"fuser 失败: {exc}") from exc
        pids = [int(x) for x in out.stdout.split()]
        return pids[0] if pids else None
    raise ProbeError("端口探针工具缺失（lsof/fuser 均不可用），拒绝判定归属")


def _port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


# ---------- 账本（data/engines-state.json，运行态、可再生成） ----------

class StateStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self) -> Path:
        return self.root / "data" / "engines-state.json"

    def read(self) -> dict:
        path = self._path()
        if not path.exists():
            return {"engines": {}}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            # 运行态损坏按空账本处理（可再生成；owned 引擎降级 foreign，可显式收编）
            return {"engines": {}}
        if not isinstance(data, dict):
            return {"engines": {}}
        data.setdefault("engines", {})
        return data

    def write(self, data: dict) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def set_engine(self, engine_id: str, entry: dict | None) -> None:
        data = self.read()
        engines = data["engines"]
        if entry is None:
            engines.pop(engine_id, None)
        else:
            engines[engine_id] = entry
        self.write(data)

    def get_sleeping(self) -> str | None:
        return self.read().get("sleeping")

    def set_sleeping(self, engine_id: str | None) -> None:
        data = self.read()
        if engine_id is None:
            data.pop("sleeping", None)
        else:
            data["sleeping"] = engine_id
        self.write(data)


# ---------- 容器发射（0.1.10 Task 2：docker 形态，经 docker CLI，零 SDK 依赖） ----------

class _DockerLauncher:
    """Lifecycle identity is distinct from permission to route. Only a running,
    tracked container with the expected name AND loopback mapping is routable.
    A confirmed owned but exited container may be removed by full ID only."""

    CREATE_TIMEOUT = 120  # can pull the image
    OP_TIMEOUT = 30
    LABEL = "org.atlasfabric.launch"
    CID = re.compile(r"[0-9a-f]{64}")
    ABSENT = re.compile(r"(?:error(?: response from daemon)?: )?no such (?:container|object)(?:: [^\r\n]+)?", re.I)

    def __init__(self, mgr: "EngineManager"):
        self.mgr = mgr

    def _docker(self, *args: str, timeout: int):
        import shutil
        binary = shutil.which("docker")
        if not binary:
            raise StartFailed("docker CLI 不可用（binary 缺失）", not_executed=True)
        try:
            return subprocess.run([binary, *args], capture_output=True, text=True,
                                  timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise StartFailed(f"docker {args[0]} 超时", outcome_unknown=True) from exc
        except OSError as exc:
            raise StartFailed(f"docker 执行失败: {exc}", not_executed=True) from exc

    @staticmethod
    def _failure(action, proc, values=()) -> str:
        detail = (proc.stderr or "").strip()
        for value in values:
            if value:
                detail = detail.replace(value, "[redacted]")
        return f"docker {action} 失败 rc={proc.returncode}: {detail[-400:]}"

    def _inspect_owned(self, engine_id: str, entry: dict) -> dict | None:
        cid = entry.get("container_id")
        token = entry.get("launch_token")
        name = f"af-{engine_id}"
        if cid is not None and (not isinstance(cid, str) or not self.CID.fullmatch(cid)):
            raise ProbeError("Docker 账本缺少有效的完整容器 ID")
        if not cid and not token:
            raise ProbeError("Docker 账本缺少容器身份")
        try:
            out = self._docker("container", "inspect", "--", cid or name, timeout=self.OP_TIMEOUT)
        except StartFailed as exc:
            raise ProbeError(exc.detail) from exc
        if out.returncode:
            if self.ABSENT.fullmatch((out.stderr or "").strip()):
                return None
            raise ProbeError(self._failure("inspect", out))
        try:
            state, = json.loads(out.stdout)
            inspected_id = state["Id"]
            if (not self.CID.fullmatch(inspected_id) or not isinstance(state["Name"], str)
                    or not isinstance(state["State"]["Running"], bool)):
                raise ValueError("invalid container metadata")
            labels = state.get("Config", {}).get("Labels") or {}
            if not isinstance(labels, dict):
                raise ValueError("invalid labels")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProbeError("docker inspect 输出不可解析") from exc
        if (cid and inspected_id != cid or state["Name"] != f"/{name}"
                or token and labels.get(self.LABEL) != token):
            raise ForeignPort("Docker 容器身份与 AF 账本不符，拒绝操作")
        return state

    @staticmethod
    def _matches_route(spec: dict, entry: dict, state: dict) -> bool:
        launch = spec.get("launch", {})
        if launch.get("runtime") != "docker" or entry.get("port") != spec["port"]:
            return False
        ports = (state.get("NetworkSettings") or {}).get("Ports") or {}
        if not isinstance(ports, dict):
            return False
        published = {key: value for key, value in ports.items() if value}
        return published == {f"{launch.get('container_port')}/tcp": [
            {"HostIp": "127.0.0.1", "HostPort": str(spec["port"])}]}

    def start(self, engine_id: str, spec: dict) -> dict:
        launch = spec["launch"]
        issues = docker_spec.validate(launch, "runtime")
        if issues:
            raise StartFailed("; ".join(f"launch.{field} {reason}" for field, reason in issues))
        token = uuid4().hex
        entry = {"runtime": "docker", "port": spec["port"],
                 "launch_token": token, "started_at": _now()}
        argv = ["create", "--name", f"af-{engine_id}", "--label", f"{self.LABEL}={token}",
                "-p", f"127.0.0.1:{spec['port']}:{launch['container_port']}"]
        for v in launch.get("volumes", []):
            host = os.path.expanduser(v["host"])
            mode = ":ro" if v.get("read_only") else ""
            argv += ["--volume", f"{host}:{v['container']}{mode}"]
        for k, v in launch.get("env", {}).items():
            argv += ["-e", f"{k}={v}"]
        argv += [*launch.get("docker_args", []), "--", launch["image"], *launch.get("args", [])]
        secrets = (*launch.get("env", {}).values(), spec.get("api_key"))
        # Journal the launch token before Docker can create anything. On a lost
        # create response, the name alone never proves the ID is ours.
        self.mgr.store.set_engine(engine_id, entry)
        try:
            proc = self._docker(*argv, timeout=self.CREATE_TIMEOUT)
            ids = proc.stdout.strip().splitlines()
            if ids and self.CID.fullmatch(ids[0]):
                entry["container_id"] = ids[0]
                self.mgr.store.set_engine(engine_id, entry)
            if proc.returncode or "container_id" not in entry:
                raise StartFailed(self._failure("create", proc, secrets),
                                  outcome_unknown=proc.returncode == 0)
            if self._inspect_owned(engine_id, entry) is None:
                raise StartFailed("刚创建的 Docker 容器已不存在")
            cid = entry["container_id"]
            result = self._docker("start", cid, timeout=self.OP_TIMEOUT)
            if result.returncode:
                raise StartFailed(self._failure("start", result, secrets))
            self.mgr._wait_ready(spec)
            state = self._inspect_owned(engine_id, entry)
            if not state or not state["State"]["Running"] or not self._matches_route(spec, entry, state):
                raise StartFailed("Docker 容器未运行或实际发布映射与引擎声明不符")
        except (EngineOpError, OSError) as exc:
            detail = str(exc)
            try:
                if "container_id" not in entry and getattr(exc, "extra", {}).get("not_executed"):
                    self._forget(engine_id)
                else:
                    state = self._inspect_owned(engine_id, entry)
                    if state:
                        self._remove(state["Id"], force=True)
                    elif "container_id" not in entry and getattr(exc, "extra", {}).get("outcome_unknown"):
                        raise ProbeError("尚不能确认 create 结果")
                    self._forget(engine_id)
            except (EngineOpError, OSError) as cleanup:
                detail += f"；清理未确认（保留账本）：{cleanup}"
            raise StartFailed(detail) from exc
        return {"status": "started", "container_id": cid, "port": spec["port"],
                "health": self.mgr.probe_health(spec)}

    @staticmethod
    def _port_state(port: int) -> tuple[str, int | None]:
        owner = port_owner(port)
        # Docker may publish without a userspace listener reported by lsof/fuser.
        return ("foreign", owner) if owner is not None or _port_listening(port) else ("stopped", None)

    def classify(self, engine_id: str, spec: dict, entry: dict) -> tuple[str, int | None]:
        try:
            state = self._inspect_owned(engine_id, entry)
        except ForeignPort:
            return "foreign", port_owner(spec["port"])
        if state is not None and state["State"]["Running"]:
            if not self._matches_route(spec, entry, state):
                raise ProbeError("Docker 实际回环发布与引擎声明不符；请先停止再重新部署",
                                 code="engine_redeploy_required", http=503)
            return "owned", None  # Docker identity does not use a host PID.
        return self._port_state(spec["port"])

    def _forget(self, engine_id: str) -> None:
        self.mgr.store.set_engine(engine_id, None)
        if self.mgr.store.get_sleeping() == engine_id:
            self.mgr.store.set_sleeping(None)

    def _remove(self, cid: str, *, force: bool = False) -> None:
        out = self._docker("rm", *(["-f"] if force else []), cid, timeout=self.OP_TIMEOUT)
        if out.returncode and not self.ABSENT.fullmatch((out.stderr or "").strip()):
            raise EngineOpError(self._failure("rm", out), http=502)

    def stop(self, engine_id: str, entry: dict, *, stopped_only: bool = False) -> dict:
        state = self._inspect_owned(engine_id, entry)
        if state is None:
            self._forget(engine_id)
            return {"status": "already_stopped"}
        cid = state["Id"]
        if state["State"]["Running"]:
            if stopped_only:
                raise EngineOpError("Docker 引擎仍在运行", code="engine_already_running", http=409)
            out = self._docker("stop", "-t", "10", cid, timeout=self.OP_TIMEOUT)
            if out.returncode and not self.ABSENT.fullmatch((out.stderr or "").strip()):
                raise EngineOpError(self._failure("stop", out), http=502)
            # Auto-remove may have removed the container; re-verify before rm.
            state = self._inspect_owned(engine_id, dict(entry, container_id=cid))
        if state is not None:
            self._remove(cid)
        self._forget(engine_id)
        try:
            kind, owner = self._port_state(entry["port"])
            note = f"port {entry['port']} still held (pid={owner})" if kind == "foreign" else None
        except ProbeError:
            note = "port release unverified (probe failed)"
        return {"status": "stopped", **({"note": note} if note else {})}

    def reconcile(self, engine_id: str, spec: dict, entry: dict) -> str:
        try:
            state = self._inspect_owned(engine_id, entry)
        except ForeignPort:
            return f"identity_mismatch: {engine_id} (retained ledger; no changes)"
        if state is None:
            self._forget(engine_id)
            return f"cleared_stale_ledger: {engine_id} (container absent)"
        if not state["State"]["Running"]:
            return f"cleanup_pending: {engine_id} (container exited; stop or start to clean up)"
        if not self._matches_route(spec, entry, state):
            return f"redeploy_required: {engine_id} (published port does not match spec)"
        return f"confirmed: {engine_id} (container {state['Id'][:12]})"


# ---------- 管理器 ----------

class _LifecycleMutex:
    """生命周期互斥门（R4 + 评审 F4）：非阻塞获取——被他人持有即 409 concurrent_switch，
    不排队挂起（否则 switch 就绪等待期间的操作会阻塞到超时）。
    RLock 同线程重入：switch/wake 内部调用 stop/start 不受影响。"""

    def __init__(self):
        self._rl = threading.RLock()

    def acquire(self, blocking: bool = True) -> bool:
        return self._rl.acquire(blocking=blocking)

    def release(self) -> None:
        self._rl.release()

    def __enter__(self):
        if not self._rl.acquire(blocking=False):
            raise EngineOpError("引擎管理操作进行中", code="concurrent_switch", http=409)
        return self

    def __exit__(self, *exc):
        self._rl.release()
        return False


class EngineManager:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.store = StateStore(root)
        self.lock = _LifecycleMutex()  # 生命周期互斥（R4/F4）；跨进程由 gateway.lock 保证
        self.switch_target: str | None = None  # None=空闲；"<id>"|"idle"（R4）
        self._health_fail: dict[str, int] = {}
        self.anomaly_sink = None  # ③-3：健康断连事件回调（make_server 注入）
        self._error_notified: set[str] = set()
        self.docker = _DockerLauncher(self)  # 0.1.10：docker 形态发射器

    # ---- 分类 ----
    def classify(self, engine_id: str, spec: dict) -> tuple[str, int | None]:
        """→ ("owned"|"foreign"|"stopped", pid_or_owner)。探针失败抛 ProbeError。
        纯读（评审 F1）：不做账本清理写副作用——view/推理/derive 并发调用本方法，
        写副作用会在 start 就绪窗内误清在途账本 → 慢启动引擎降级 foreign 不可管理。
        清理职责归 stop（本就清账本）与 reconcile（cleared_stale_ledger）。"""
        port = spec["port"]
        entry = self.store.read()["engines"].get(engine_id)
        if entry and entry.get("runtime") == "docker":  # 0.1.10：容器条目按容器归属
            return self.docker.classify(engine_id, spec, entry)
        if not entry and spec["launch"].get("runtime") == "docker":
            return self.docker._port_state(port)
        owner = port_owner(port)
        if entry and pid_alive(entry.get("pid")) and owner == entry.get("pid"):
            return "owned", entry["pid"]
        if owner is not None:
            return "foreign", owner
        return "stopped", None

    # ---- 启动 ----
    def start(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            kind, owner = self.classify(engine_id, spec)
            if kind == "owned":
                raise EngineOpError("already_running", code="engine_already_running", http=409)
            if kind == "foreign":
                raise ForeignPort(f"端口 {spec['port']} 已被 PID {owner} 持有（非 AF 账本）",
                                  owner_pid=owner)
            entry = self.store.read()["engines"].get(engine_id)
            if entry and entry.get("runtime") == "docker":
                # An exited container still reserves the name; retire it by ID.
                self.docker.stop(engine_id, entry, stopped_only=True)
            if "runtime" in spec["launch"]:
                return self.docker.start(engine_id, spec)
            argv = spec["launch"]["argv"]
            env = {**os.environ, **spec["launch"].get("env", {})}
            log_dir = self.root / "logs" / "engines"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / f"{engine_id}.log"
            with open(log_file, "ab") as logf:
                proc = subprocess.Popen(
                    argv, env=env, stdout=logf, stderr=subprocess.STDOUT,
                    start_new_session=True)
            entry = {"pid": proc.pid, "port": spec["port"], "started_at": _now()}
            self.store.set_engine(engine_id, entry)
            try:
                self._wait_ready(spec)
                # 评审 M2：就绪 ≠ 归属——classify 与 bind 之间外部进程可能抢注端口
                winner = port_owner(spec["port"])
                if winner != proc.pid:
                    raise StartFailed(
                        f"端口 {spec['port']} 就绪后归属异常（PID {winner} 抢先），已回滚",
                        owner_pid=winner)
            except EngineOpError:
                self._kill_process_group(proc.pid, grace=3)
                self.store.set_engine(engine_id, None)
                raise
            return {"status": "started", "pid": proc.pid, "port": spec["port"],
                    "health": self.probe_health(spec)}

    def _wait_ready(self, spec: dict) -> None:
        timeout = int(spec.get("ready_timeout", 60))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _port_listening(spec["port"]):
                return
            time.sleep(0.2)
        raise StartFailed(f"引擎 {timeout}s 内未就绪（端口 {spec['port']} 未监听）")

    # ---- 健康 ----
    def probe_health(self, spec: dict) -> str:
        """healthy（/health 或 /v1/models 200）｜starting（端口在、HTTP 未就绪）｜
        unreachable（端口不在）。进程已起 ≠ 模型就绪：三态如实。"""
        port = spec["port"]
        if not _port_listening(port):
            return "unreachable"
        for path in ("/health", "/v1/models"):
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}{path}", timeout=2) as r:
                    if r.status == 200:
                        return "healthy"
            except (urllib.error.URLError, OSError):
                continue
        return "starting"

    # ---- 停止 ----
    def stop(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            entry = self.store.read()["engines"].get(engine_id)
            if entry and entry.get("runtime") == "docker":
                return self.docker.stop(engine_id, entry)
            kind, owner = self.classify(engine_id, spec)
            if kind == "foreign":
                raise ForeignPort(f"端口 {spec['port']} 由 PID {owner} 持有，非 AF 自有，拒绝停止",
                                  owner_pid=owner)
            pid = entry.get("pid") if entry else None
            if kind == "stopped" or not pid:
                self.store.set_engine(engine_id, None)
                if self.store.get_sleeping() == engine_id:
                    self.store.set_sleeping(None)
                return {"status": "already_stopped"}
            self._kill_process_group(pid, grace=10)
            self.store.set_engine(engine_id, None)
            if self.store.get_sleeping() == engine_id:
                self.store.set_sleeping(None)
            note = None
            try:
                still = port_owner(spec["port"])
                if still is not None:
                    note = f"port {spec['port']} still held by pid {still}"
            except ProbeError:
                note = "port release unverified (probe failed)"
            return {"status": "stopped", **({"note": note} if note else {})}

    def _kill_process_group(self, pid: int, grace: float) -> None:
        for sig, wait_s in ((signal.SIGTERM, grace), (signal.SIGKILL, 5)):
            try:
                pgid = os.getpgid(pid)
            except ProcessLookupError:
                break
            try:
                os.killpg(pgid, sig)
            except ProcessLookupError:
                break
            except PermissionError as exc:
                # macOS 沙箱/竞态下 killpg 可 EPERM：回退直杀 pid（同 uid 子进程）
                print(f"[engine-kill] killpg({pgid},{sig.name}) EPERM: {exc}; "
                      f"fallback os.kill({pid})", file=sys.stderr)
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    break
                except PermissionError as exc2:
                    print(f"[engine-kill] os.kill({pid},{sig.name}) EPERM: {exc2}",
                          file=sys.stderr)
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                if self._dead(pid):
                    break
                time.sleep(0.1)
            if self._dead(pid):
                break
        self._reap(pid)

    @staticmethod
    def _dead(pid: int) -> bool:
        try:
            waited, _ = os.waitpid(pid, os.WNOHANG)
            return waited == pid  # 成功 reap = 已死
        except ChildProcessError:
            pass  # 非本进程子进程 → 以 kill(pid,0) 为准
        except OSError:
            return False
        try:
            os.kill(pid, 0)
            return False  # 信号可达 = 活着
        except ProcessLookupError:
            return True
        except PermissionError:
            return False  # EPERM = 活着（EPERM 不是死）

    @staticmethod
    def _reap(pid: int) -> None:
        for _ in range(3):
            try:
                os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError):
                return
            time.sleep(0.05)

    # ---- 显式收编（R2 修订：不自动收养；等价所有权交接的人工动作） ----
    def adopt(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            entry = self.store.read()["engines"].get(engine_id) or {}
            if spec["launch"].get("runtime") == "docker" or entry.get("runtime") == "docker":
                raise EngineOpError("Docker 引擎只接受 AF 自启容器，拒绝按 PID 收编",
                                    code="engine_adopt_not_supported", http=409)
            kind, owner = self.classify(engine_id, spec)
            if kind == "owned":
                raise EngineOpError("already owned", code="engine_already_running", http=409)
            if kind == "stopped":
                raise EngineOpError("无进程可收编", code="engine_not_running", http=409)
            self.store.set_engine(engine_id, {"pid": owner, "port": spec["port"],
                                              "started_at": _now(), "adopted": True})
            return {"status": "adopted", "pid": owner}

    # ---- reconcile（R8：仅 AF 自有域） ----
    def reconcile(self, engines_cfg: dict) -> dict:
        actions: list[str] = []
        with self.lock:
            for eid, spec in engines_cfg.items():
                entry = self.store.read()["engines"].get(eid)
                if entry and entry.get("runtime") == "docker":
                    actions.append(self.docker.reconcile(eid, spec, entry))
                elif entry and not pid_alive(entry.get("pid")):
                    owner = port_owner(spec["port"])
                    if owner is None:
                        self.store.set_engine(eid, None)
                        actions.append(f"cleared_stale_ledger: {eid} (pid dead, port free)")
                    else:
                        actions.append(f"foreign_port: {eid} held by pid {owner} "
                                       f"(ledger dead; adopt 显式收编后才可管理)")
                elif entry:
                    actions.append(f"confirmed: {eid} (pid {entry['pid']})")
                else:
                    actions.append(f"untracked: {eid} (未启动)")
        return {"actions": actions}

    # ---- sleep/wake（R6：wake = 停 + 重部署，IF vLLM 同语义） ----
    def sleep(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            kind, _ = self.classify(engine_id, spec)
            if kind != "owned":
                raise ForeignPort("仅 AF 自有引擎可睡眠") if kind == "foreign" else \
                    EngineOpError("引擎未运行", code="engine_not_running", http=409)
            if not (spec.get("sleep") or {}).get("enabled"):
                raise EngineOpError("该引擎未声明 sleep 支持",
                                    code="sleep_not_supported", http=400)
            if self.store.get_sleeping() is not None:
                raise EngineOpError("系统同时只允许一个引擎睡眠（IF 语义）",
                                    code="sleep_slot_busy", http=409)
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{spec['port']}/sleep?level=2", method="POST",
                    data=b"")
                with urllib.request.urlopen(req, timeout=30) as r:
                    if r.status != 200:
                        raise EngineOpError(f"引擎睡眠端点返回 {r.status}",
                                            code="engine_sleep_failed", http=502)
            except urllib.error.HTTPError as exc:
                raise EngineOpError(f"引擎睡眠端点返回 {exc.code}",
                                    code="engine_sleep_failed", http=502) from exc
            except (urllib.error.URLError, OSError) as exc:
                raise EngineOpError(f"引擎睡眠请求失败: {exc}",
                                    code="engine_sleep_failed", http=502) from exc
            self.store.set_sleeping(engine_id)
            return {"status": "sleeping"}

    def wake(self, engine_id: str, spec: dict) -> dict:
        # IF wake_vllm = kill + 重部署（process_manager/vllm.py:356-366）；AF 同语义：
        # 先清睡眠态 → stop（若进程已在）→ start 重部署。
        with self.lock:
            if self.store.get_sleeping() != engine_id:
                raise EngineOpError("引擎不在睡眠态", code="engine_not_sleeping", http=409)
            self.store.set_sleeping(None)
            kind, _ = self.classify(engine_id, spec)
            if kind == "foreign":
                raise ForeignPort("进程归属异常，拒绝唤醒")
            if kind == "owned":
                self.stop(engine_id, spec)
            return self.start(engine_id, spec)

    # ---- switch（R4/R5：互斥 + idle 逃生 + exclusive 换血 + 失败回滚） ----
    def switch(self, target: str, engines_cfg: dict) -> dict:
        # 互斥检查必须先于锁等待：首个 switch 全程持锁（含就绪等待），
        # 若先 with lock 再查 switch_target，并发请求只会排队后查到 None，409 永不可达。
        # 非 idle 目标不排队（锁被占 → 409 concurrent_switch）；idle 永远逃生（阻塞等锁）。
        if not self.lock.acquire(blocking=(target == "idle")):
            raise EngineOpError("切换进行中", code="concurrent_switch", http=409)
        try:
            if target == "idle":
                self.switch_target = "idle"
                try:
                    stopped = []
                    for eid, spec in engines_cfg.items():
                        kind, _ = self.classify(eid, spec)
                        if kind == "owned":
                            self.stop(eid, spec)
                            stopped.append(eid)
                    return {"status": "idle", "stopped": stopped}
                finally:
                    self.switch_target = None
            spec = engines_cfg.get(target)
            if spec is None:
                raise EngineOpError(f"未知引擎 {target}", code="no_such_engine", http=404)
            self.switch_target = target
            try:
                owned_exclusive = []
                for eid, s in engines_cfg.items():
                    if eid == target or s["gpu_role"] != "exclusive":
                        continue
                    kind, _ = self.classify(eid, s)
                    if kind == "owned":
                        owned_exclusive.append(eid)
                # 评审 F2/F3：目标态先短路——不得先停自有引擎再回滚
                kind, owner = self.classify(target, spec)
                if kind == "foreign":
                    raise ForeignPort(
                        f"切换目标端口 {spec['port']} 被 PID {owner} 持有（非 AF 账本）",
                        owner_pid=owner)
                if kind == "owned":
                    # 已激活语义（IF 同款）：目标是自有在跑引擎 → 停其他自有 exclusive 后成功
                    stopped = []
                    for old in owned_exclusive:
                        self.stop(old, engines_cfg[old])
                        stopped.append(old)
                    return {"status": "already_active", "engine": target, "stopped": stopped}
                rolled: list[str] = []
                for old in owned_exclusive:
                    self.stop(old, engines_cfg[old])
                    rolled.append(old)
                try:
                    out = self.start(target, spec)
                except EngineOpError as exc:
                    rollback = []
                    for old in rolled:
                        try:
                            self.start(old, engines_cfg[old])
                            rollback.append({"engine": old, "status": "succeeded"})
                        except EngineOpError as exc2:
                            rollback.append({"engine": old, "status": "failed",
                                             "detail": str(exc2)})
                    raise StartFailed(f"切换失败: {exc.detail}",
                                      rollback=rollback) from exc
                return {"status": "started", "engine": target, "stopped": rolled,
                        "pid": out.get("pid"),  # docker 形态无宿主 pid（0.1.10）
                        "container_id": out.get("container_id")}
            finally:
                self.switch_target = None
        finally:
            self.lock.release()

    # ---- reset（R8 降级语义：停全部自有引擎 + 清账本/睡眠态；无 CUDA 清理） ----
    def reset(self, engines_cfg: dict) -> dict:
        with self.lock:
            stopped = []
            for eid, spec in engines_cfg.items():
                kind, _ = self.classify(eid, spec)
                if kind == "owned":
                    self.stop(eid, spec)
                    stopped.append(eid)
            self.store.set_sleeping(None)
            return {"status": "reset", "stopped": stopped}

    # ---- 视图 ----
    def view(self, engines_cfg: dict) -> dict:
        engines = {}
        for eid, spec in engines_cfg.items():
            try:
                kind, pid = self.classify(eid, spec)
            except ProbeError:
                kind, pid = "unknown", None
            health = None
            if kind == "owned":
                health = self.probe_health(spec)
                # R7：连续失败计数在视图刷新时推进；healthy 归零；无 watchdog（0.1.3）
                if health == "healthy":
                    self._health_fail[eid] = 0
                else:
                    self._health_fail[eid] = self._health_fail.get(eid, 0) + 1
            else:
                self._health_fail.pop(eid, None)  # 非自有态不携带历史
            fails = self._health_fail.get(eid, 0)
            error_now = fails >= 5
            if error_now and eid not in self._error_notified:
                self._error_notified.add(eid)
                if self.anomaly_sink is not None:
                    try:
                        self.anomaly_sink(
                            category="model", severity="error",
                            model=(spec.get("models") or [None])[0],
                            message="engine health failing",
                            status_code=None,
                            possible_cause="引擎进程失联或反复启动失败（连续 5 次健康检查失败）",
                            detail=f"engine={eid} streak={fails}")
                    except Exception:
                        pass  # 观测失败不扰管理面
            elif not error_now:
                self._error_notified.discard(eid)
            engines[eid] = {
                "type": spec["type"], "models": spec["models"], "port": spec["port"],
                "gpu_role": spec["gpu_role"], "ownership": kind,
                "pid": pid, "health": health,
                "error": error_now,  # R7：连续 5 次失败仅标 error（watchdog 不进 0.1.3）
                "sleep_supported": bool((spec.get("sleep") or {}).get("enabled")),
                "sleeping": self.store.get_sleeping() == eid,
            }
        return {"engines": engines, "switch_target": self.switch_target}

    # ---- GPU 派生 + VRAM 尽力读取（R3） ----
    def derive_gpu_mode(self, engines_cfg: dict) -> tuple[str, dict]:
        exclusive, shared = [], []
        sleeping = self.store.get_sleeping()
        for eid, spec in engines_cfg.items():
            try:
                kind, _ = self.classify(eid, spec)
            except ProbeError:
                continue
            if kind != "owned":
                continue
            if eid == sleeping:
                continue  # exclusive 睡眠即释放（IF 语义）
            if spec["gpu_role"] == "exclusive":
                exclusive.append(eid)
            elif spec["gpu_role"] == "shared":
                shared.append(eid)
        mode = "exclusive" if exclusive else ("shared" if shared else "idle")
        return mode, {"exclusive": exclusive, "shared": shared}

    def gpu_view(self, engines_cfg: dict) -> dict:
        mode, slots = self.derive_gpu_mode(engines_cfg)
        vram = read_nvidia_smi()
        view = {"mode": mode, **slots, "source": vram["source"],
                "vram_used_mb": vram.get("vram_used_mb"),
                "vram_total_mb": vram.get("vram_total_mb"),
                "util_pct": vram.get("util_pct")}
        used = vram.get("vram_used_mb")
        if mode == "idle" and isinstance(used, int) and used > 1024:
            view["external_hint"] = True  # AF idle 但显存显著占用：外部进程可能占用
        return view


def read_nvidia_smi() -> dict:
    """nvidia-smi 尽力读取；不可用 → source=unavailable，数值 null（不伪造）。"""
    import shutil
    binary = shutil.which("nvidia-smi")
    if not binary:
        return {"source": "unavailable"}
    try:
        out = subprocess.run(
            [binary, "--query-gpu=memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5)
    except subprocess.SubprocessError:
        return {"source": "unavailable"}
    if out.returncode != 0 or not out.stdout.strip():
        return {"source": "unavailable"}
    try:
        used_s, total_s, util_s = out.stdout.strip().splitlines()[0].split(", ")
        return {"source": "nvidia-smi", "vram_used_mb": int(used_s),
                "vram_total_mb": int(total_s), "util_pct": int(util_s)}
    except (ValueError, IndexError):
        return {"source": "unavailable"}
