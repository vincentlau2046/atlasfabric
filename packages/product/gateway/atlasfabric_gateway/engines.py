# 引擎进程管理（③-2 Task 2）：spawn/探活/停止 + 所有权账本 + GPU 尽力读取。
# 红线（计划 R2）：AF 只对「账本 PID 且端口归属一致」的自有引擎发信号；
# 探针 fail-visible（IF platform/probe.py 教训：吞异常会把在跑引擎误报 stopped）。
from __future__ import annotations

import http.client
import hashlib
import json
import os
import signal
import socket
import re
import stat
import subprocess
import uuid
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config
from . import device as device_mod
from . import device_contract
from . import readiness
from . import reclaim_txn
from . import host_leases
from . import launch_txn

# 0.1.72 P2：Linux 工作站显式桌面 GUI 占用白名单（仅当 spec.occupancy_policy.allow_desktop_gui=True
# 时启用；默认恒 fail-closed，任何未知进程或超显存上限进程仍严拒）。
_WORKSTATION_DESKTOP_GUI_BASENAMES = frozenset({
    "xdg-desktop-portal-gnome",
    "gnome-shell",
    "gnome-text-editor",
    "chrome",
    "chromium",
    "chromium-browser",
    "firefox",
    "xorg",
    "xwayland",
    "mutter",
    "code",
    "electron",
    "deepseek-harness",
    "nautilus",
    "gjs",
    "webkitwebprocess",
    "kwin_wayland",
})


def is_managed_spec(spec: dict | None) -> bool:
    """P3 统一受管规格判定：含 managed_adapter、device 声明或 verify_served_model 的
    引擎视为受管引擎（与 legacy 非受管引擎明确分界，后者零行为回退）。"""
    if not isinstance(spec, dict):
        return False
    return bool(spec.get("managed_adapter")
                or spec.get("device")
                or spec.get("verify_served_model"))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """A-ENG5 安全评审 M2①：健康探针不跟随重定向——redirect_request 返回
    None 使 urlopen 对 3xx 抛 HTTPError（URLError 子类，探针按非就绪处理），
    健康判定绝不来自重定向目标。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _no_redirect_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirectHandler)


_HEALTH_PROBE_TIMEOUT_S = 2.0  # 单探针 socket 超时（既有值显式化）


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


class DockerUnavailable(EngineOpError):
    """B5-15：docker CLI/daemon 缺失 fail-visible（不重试；管理面 502 同族）。"""
    code = "docker_unavailable"
    http = 502


_DOCKER_NAME_PREFIX = "af-"  # 自有容器名空间红线：AF 只处置 af-<engine_id>
_DOCKER_CMD_TIMEOUT_S = 10   # inspect/version/rm 有界；run 不限时（拉取镜像合法耗时）
# docker stop 专属预算：grace -t 10 吃满（PID 1 未装 SIGTERM 处理的容器——
# python http.server 等——SIGTERM 被内核对 PID 1 的默认忽略语义吞掉，实测
# 10.17s 才收场）+ 守护进程开销余量；预算 ≤ grace 时停止恒超时误报
# docker_stop_failed（S10 隔离 docker e2e @docker 29.1.3 实证）
_DOCKER_STOP_TIMEOUT_S = 30
SYNTHETIC_IMAGE_PREFIX = "af-synthetic/"  # S3c-5：合成镜像保留命名空间（永不外拉）


def resolve_launch_argv(argv: list[str], params: dict | None) -> list[str]:
    """launch.argv 参数占位符替换（块11 O5 缺口4，R-O5-3）：
    spec.params:{ctx_size, batch_size} → 模板 {ctx}/{batch_size}。

    三态：有 params 有占位符 → 替换；有 params 无占位符 → argv 原样；
    无 params → argv 原样（逐字节不变）。params 由写路径 _validate_engines
    把关（结构化两键齐备、正 int）；此处防御性取值——仅正值 int 参与替换
    （手改 engines.json 的半形 params 不产生 "None"/异常串注入 argv，缺值
    占位符原样保留、引擎侧 fail-visible），且不原地改写入参。"""
    if not isinstance(params, dict):
        return list(argv)
    out = list(argv)
    ctx = params.get("ctx_size")
    batch = params.get("batch_size")
    if isinstance(ctx, int) and not isinstance(ctx, bool) and ctx > 0:
        out = [a.replace("{ctx}", str(ctx)) for a in out]
    if isinstance(batch, int) and not isinstance(batch, bool) and batch > 0:
        out = [a.replace("{batch_size}", str(batch)) for a in out]
    return out


def normalize_image_ref(image) -> str:
    """S3d-4 + S3e-2(b)：Docker 引用归一——剥 @digest（repo 段取 @ 前）、
    registry-1.docker.io/、index.docker.io/、docker.io/ 前缀并小写（结果仅
    用于保留命名空间比较，发射仍用原文）。"""
    ref = str(image or "").strip().lower()
    ref = ref.split("@", 1)[0]  # digest 形式：repo 段取 @ 前
    for prefix in ("registry-1.docker.io/", "index.docker.io/", "docker.io/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
            break
    return ref

# S3b-1/S3c-3（R-O3-7 v1 口径）：bind-mount 宿主路径 denylist——spec 写入者
# 本就持有 launch.argv=宿主任意执行（可写挂载对其不构成提权），本门封的是
# 「容器内工作负载（外部镜像，信任面不同）触达宿主密钥/容器运行时」：根路径、
# socket 文件、docker/containerd/podman 运行时 socket 名、系统目录（运行时
# socket/凭据聚集地）。denylist 宁可误拒不可漏放；`..` 不做字符串特判——
# 统一 realpath 归一后过检查；完整 operator-owned allowlist 重审窗口=收官
# 审计（评审三批 #2：目录型 socket 暴露=同窗口重审）。
_RUNTIME_SOCKET_MARKS = ("docker", "containerd", "podman")
_SYSTEM_DIR_DENYLIST = ("/proc", "/sys", "/dev", "/run", "/var/run", "/etc")


def _container_name(engine_id: str) -> str:
    return f"{_DOCKER_NAME_PREFIX}{engine_id}"


def _container_port_of(spec: dict) -> int:
    """块13 #8（O3 :147c 延窗收口）：spec 侧 container_port 表达——真镜像
    （固定内部端口）接入通道。缺省=spec.port（零行为变化）；写路径
    _validate_engines 已校验 int∈[1,65535]，发射面对持久化旧形态兜底
    同口径（非法即 StartFailed，账本不落半态）。"""
    value = spec.get("container_port")
    if value is None:
        return spec["port"]
    if isinstance(value, bool) or not isinstance(value, int) \
            or not (1 <= value <= 65535):
        raise StartFailed(
            f"container_port must be an integer in [1, 65535]（{value!r}）")
    return value


def _inspect_payload_verify(data, *, cid, expect_instance, expect_generation,
                            host_port, container_port, device_value,
                            require_running: bool = True) -> int:
    """inspect json 载荷完整同代证据核——纯面下沉 device_contract
    （⑥轮：reclaim_txn 完成入口与 engines 预检共享单点），本名保留为
    兼容别名（调用点零改动）。"""
    return device_contract.inspect_payload_verdict(
        data, cid=cid, expect_instance=expect_instance,
        expect_generation=expect_generation, host_port=host_port,
        container_port=container_port, device_value=device_value,
        require_running=require_running)


def mount_field_issue(value: str) -> str | None:
    """S3c-1：--mount 结构化语法字段文法——host/container 含 `:` `,` 或空白
    会被 Docker 另行切分（校验串≠实际挂载的解析歧义），一律拒绝。"""
    if any(c in value for c in (":", ",")) or any(c.isspace() for c in value):
        return (f"must not contain ':', ',' or whitespace"
                f"（结构化 --mount 字段文法：{value!r}）")
    return None


def bind_mount_host_issues(host: str) -> list[str]:
    """docker volumes host 路径 v1 安全检查（S3b-1/S3c-3/S3d-3；写路径校验
    与发射重检共用同一实现）；返回 issue 片段列表。denylist 条目比较前各自
    realpath（平台无谓——macOS 别名 /var/run→/private/var/run 同族）。"""
    issues: list[str] = []
    real = os.path.realpath(host)  # 归一（含 ..、symlink 解析；缺失路径按词法）
    if real == os.sep:
        issues.append("must not be the filesystem root（/）")
    for d in _SYSTEM_DIR_DENYLIST:
        d_real = os.path.realpath(d)  # S3d-3：条目亦归一
        if real == d_real or real.startswith(d_real + os.sep):
            issues.append(f"must not bind a system directory（{d_real}/ 之下）")
            break
    for p in dict.fromkeys((host, real)):
        try:
            if stat.S_ISSOCK(os.stat(p).st_mode):
                issues.append(f"must not be a socket file（{p}）")
                break
        except OSError:
            pass  # 不存在/不可 stat：交由发射期与 manifest 派生面处置
    for p in dict.fromkeys((host, real)):
        base = os.path.basename(p).lower()
        if base.endswith(".sock") and any(m in base
                                          for m in _RUNTIME_SOCKET_MARKS):
            issues.append(f"must not reference a container runtime socket（{p}）")
            break
    return issues


def bind_mount_launch_issues(host: str) -> list[str]:
    """S3c-2（TOCTOU）：发射时重检——写路径校验与发射之间路径可被替换
    （symlink/swap）；缺省/不可解析即拒。"""
    if not os.path.exists(host):
        return [f"path does not exist at launch（{host}）"]
    return bind_mount_host_issues(host)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- 探针 ----------

def pid_alive(pid: int) -> bool:
    if pid is None or pid <= 0:
        return False
    if sys.platform == "win32":
        from . import win_platform
        return win_platform.inspect_process(pid).get("state") != "dead"
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # EPERM = 进程存在、属他人


def port_owner(port: int, host: str = "127.0.0.1") -> int | None:
    """端口→PID。macOS 用 lsof，Linux 用 fuser；工具失败抛 ProbeError（fail-visible），
    不吞成 None——否则在跑引擎会被误报 stopped。8209308884③：退出码严格
    ——rc=0=有匹配（解析 stdout）、rc=1=无匹配（确定无占用→None）、
    rc>=2=工具失败（空输出也不得当空闲）→ ProbeError。"""
    import shutil
    if shutil.which("lsof"):
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                                 capture_output=True, text=True, timeout=5)
        except subprocess.SubprocessError as exc:
            raise ProbeError(f"lsof 失败: {exc}") from exc
        if getattr(out, "returncode", 1) >= 2:
            raise ProbeError(
                f"lsof 退出码 {out.returncode}（工具失败）——端口占用不可判定"
                f"：{(out.stderr or '').strip()[:200]}")
        pids = [int(x) for x in out.stdout.split()]
        return pids[0] if pids else None
    if shutil.which("fuser"):
        try:
            out = subprocess.run(["fuser", f"{port}/tcp"],
                                 capture_output=True, text=True, timeout=5)
        except subprocess.SubprocessError as exc:
            raise ProbeError(f"fuser 失败: {exc}") from exc
        if getattr(out, "returncode", 1) >= 2:
            raise ProbeError(
                f"fuser 退出码 {out.returncode}（工具失败）——端口占用不可判定"
                f"：{(out.stderr or '').strip()[:200]}")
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


def _spec_fp(spec: dict) -> str:
    """Q04 D2：声明摘要指纹（canonical json sha256 前 16 位）——start/docker/
    adopt 三写点入 StateStore entry.spec_fp；view 派生 spec_match 对照当前声明。
    canonical 形制与 cloud.provider_fingerprint 同源（sort_keys+紧凑分隔符）。"""
    canonical = json.dumps(spec, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


PENDING_RECLAIM_CODE = "pending_reclaim"


class _ReceiptUnusable(Exception):
    """回收收据损坏/不可读（扫描①：不得当 missing——零写零信号阻断）。"""


class LaunchEvidenceUnknown(RuntimeError):
    """launcher 内创建未知/已创建失败（阻断留证）内部载体——统一归一后以
    RuntimeError 形态传播给 launch_txn（post-spawn → pending_verify）。"""


def _block(reason: str) -> LaunchEvidenceUnknown:
    return LaunchEvidenceUnknown(f"{reason}——创建未知/已创建：阻断留证")  # R4b 统一「待回收」reason_code


_ENTRY_UNSET = object()  # is_managed_object entry 缺省哨兵（F4 点核轮二：None=调用方已判定查无，不重读）


class EngineManager:
    def __init__(self, root: Path, *, runner=None, clock=None,
                 lease_state_dir=None, device_runner=None,
                 occupancy_prober=None, stat_reader=None, platform=None):
        self.root = Path(root)
        self.store = StateStore(root)
        self.lock = _LifecycleMutex()  # 生命周期互斥（R4/F4）；跨进程由 gateway.lock 保证
        self.switch_target: str | None = None  # None=空闲；"<id>"|"idle"（R4）
        self._health_fail: dict[str, int] = {}
        self.anomaly_sink = None  # ③-3：健康断连事件回调（make_server 注入）
        self._error_notified: set[str] = set()
        # S4：docker CLI 子进程调用面（可注入；默认 subprocess.run）——仅容器
        # 发射路径使用，进程发射路径 subprocess.Popen 零改动（R-O3-5）
        self._runner = runner if runner is not None else subprocess.run
        # R4b：设备声明解析采集面（可注入）、租约域（同用户共享；测试隔离
        # 注入）、宿主 compute 占用只读观测面（可注入；None=缺省采集器）
        self.device_runner = device_runner
        self.lease_state_dir = lease_state_dir or host_leases.DEFAULT_STATE_DIR
        self.occupancy_prober = occupancy_prober
        # Mac 票 8184409413 阻塞①：进程实例启动时间 reader（holder 双核证据
        # 源）单一事实源注入——Linux /proc、darwin ps lstart（LC_ALL=C）；
        # 测试注入不依赖真机 /proc。resolve/reconcile 双核同源接线=R4c 强制。
        self._stat_reader = stat_reader if stat_reader is not None \
            else device_contract.stat_start_time
        # Mac 并案票 8186288304：平台注入 seam（判定逻辑不变——缺省仍
        # sys.platform；测试固定 linux/darwin 不依赖真机平台）
        self._platform = platform if platform is not None else sys.platform
        # §3.2（8191181818）：单调时钟 seam（注入面）——证据/就绪共享
        # deadline 用单调基（immune 墙钟跳变），测试注入受控时钟
        self._monotonic = time.monotonic
        # S9：idle reaper 时基（epoch 秒，与账本 started_at 同一时间基）与
        # 数据面在途/活动记账（内存态，重启归零=重新计时）
        self._clock = clock if clock is not None else time.time
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, int] = {}
        self._last_activity: dict[str, float] = {}
        # S9b-4：代际绑定——换代（停止/ forget）+1，旧请求 end 自动 no-op；
        # S9b-3：draining 标记（reaper 判停后、stop 完成前新请求按未就绪改道）
        self._generation: dict[str, int] = {}
        self._draining: set[str] = set()
        # S7：引擎健康快照缓存（EngineHealthMonitor 独立节拍写入；数据面/
        # 池就绪门快照读，不在此现做探活）。S7b-2：观测绑运行实例代 + 探活
        # 目标身份（端口+health 路径）；S7b-1：新鲜度窗口（过期=未观测）。
        self._health_cache: dict[str, dict] = {}
        self.health_ttl_s: float = 90.0  # make_server 按 2×采集节拍覆写

    @staticmethod
    def _normalized_occupancy(rows):
        """观测面统一形状门（安全扫描 F1 并入）：注入面与缺省采集器同标准
        ——非 list/tuple / 行非 dict / pid 非 int 或 bool / uuid 非非空 str
        → None（unknown 不猜）；无 uuid 行不得当「非目标卡」放行。
        8209308884③：uuid 非 canonical 合法形（is_valid_device_uuid）=
        不可归属证据——整面按不可观测处置（None），非法行不得当「他卡」
        放行资源判定。"""
        if not isinstance(rows, (list, tuple)):
            return None
        out = []
        for row in rows:
            if not isinstance(row, dict):
                return None
            pid_, uuid_ = row.get("pid"), row.get("uuid")
            if isinstance(pid_, bool) or not isinstance(pid_, int) \
                    or not isinstance(uuid_, str) or not uuid_.strip() \
                    or not device_contract.is_valid_device_uuid(uuid_):
                return None
            out.append({"pid": pid_, "uuid": uuid_})
        return out

    def _probe_occupancy(self, timeout_s: float = 5.0, *,
                         spec: dict | None = None):
        """宿主 compute 占用只读观测（缺省采集器）：nvidia-smi
        --query-compute-apps=pid,gpu_uuid --format=csv,noheader →
        [{"pid", "uuid"}]；不可观测/畸形 → None（unknown 不猜——调用方按
        「占用未知不抢占/阻断留证」处置）。
        0.1.72 P2：仅当 spec 显式开启 occupancy_policy.allow_desktop_gui=True
        时查询进程名与显存，仅滤除白名单内且显存 ≤ max_desktop_process_mib 的
        桌面 GUI 上下文；任何未知进程或超限显存仍原样保留为 occupied。"""
        prober = self.occupancy_prober
        if prober is not None:
            return self._normalized_occupancy(prober())
        policy = (spec or {}).get("occupancy_policy") \
            if isinstance(spec, dict) else None
        allow_gui = isinstance(policy, dict) \
            and policy.get("allow_desktop_gui") is True
        if allow_gui:
            raw_cap = policy.get("max_desktop_process_mib", 1024)
            if isinstance(raw_cap, bool) or not isinstance(raw_cap, int) \
                    or not (1 <= raw_cap <= 4096):
                return None
            try:
                r = (self.device_runner or subprocess.run)(
                    ["nvidia-smi",
                     "--query-compute-apps=pid,gpu_uuid,process_name,used_gpu_memory",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=timeout_s)
            except (OSError, subprocess.SubprocessError):
                return None
            if getattr(r, "returncode", 1) != 0:
                return None
            rows = []
            for ln in (r.stdout or "").splitlines():
                if not ln.strip():
                    continue
                head = ln.split(",", 2)
                if len(head) < 3:
                    return None
                pid_s, uuid_s, tail = head[0].strip(), head[1].strip(), head[2]
                if not pid_s or not uuid_s or "," not in tail:
                    return None
                proc_field, used_field = tail.rsplit(",", 1)
                try:
                    pid_i = int(pid_s)
                except ValueError:
                    return None
                proc_tokens = proc_field.strip().split()
                proc_base = os.path.basename(proc_tokens[0]).lower() if proc_tokens else ""
                try:
                    used_mib = int(float(used_field.strip()))
                except ValueError:
                    used_mib = raw_cap + 1  # 显存不可读=保守不豁免
                if proc_base in _WORKSTATION_DESKTOP_GUI_BASENAMES \
                        and 0 <= used_mib <= raw_cap:
                    continue
                rows.append({"pid": pid_i, "uuid": uuid_s})
            return self._normalized_occupancy(rows)
        try:
            r = (self.device_runner or subprocess.run)(
                ["nvidia-smi", "--query-compute-apps=pid,gpu_uuid",
                 "--format=csv,noheader"], capture_output=True, text=True,
                timeout=timeout_s)
        except (OSError, subprocess.SubprocessError):
            return None
        if getattr(r, "returncode", 1) != 0:
            return None
        rows = []
        for ln in (r.stdout or "").splitlines():
            if not ln.strip():
                continue          # 空行无数据
            parts = [c.strip() for c in ln.split(",")]
            # 非空行解析失败=观测畸形 → None（unknown）——静默 continue 会
            # 把全畸形响应变 [] 误判 clear（R4b 票⑤）；空 uuid 列同罪
            if len(parts) < 2 or not parts[0] or not parts[1]:
                return None
            try:
                rows.append({"pid": int(parts[0]), "uuid": parts[1]})
            except ValueError:
                return None
        return self._normalized_occupancy(rows)

    def _occupancy_gate_pre_reserve(self, value: str, *,
                                    spec: dict | None = None) -> None:
        """发射前占用闸（F4 钉①：只读采集在 reserve 前完成；无租约行≠
        GPU 空闲不抢占）：不可观测/外部占用 → StartFailed（零 spawn 零账）。"""
        occ = self._probe_occupancy(spec=spec)
        if occ is None:
            raise StartFailed("宿主占用不可观测——不抢占（无租约行≠空闲）")
        # 按目标 UUID 过滤（R4b 票①）：他卡外部占用不阻断本卡分配；
        # 同 PID 多 GPU 行按行计——持目标卡即 occupied
        target_pids = [row["pid"] for row in occ
                       if device_contract._same_uuid(row.get("uuid"), value)]
        verdict = device_contract.external_occupancy_verdict(
            {"compute_pids": target_pids, "managed_pids": []})
        if verdict != "clear":
            raise StartFailed(
                f"目标设备存在未收编占用（{verdict}）——不抢占")

    def _onsite_evidence_check(self, pid: int, value: str, *,
                               attempts: int = 5, poll: float = 0.2,
                               sleep_fn=None, deadline=None,
                               exit_check=None, spec: dict | None = None) -> None:
        """现场证据核（commit 前；R4b 票⑥有界重试窗）：CUDA 上下文延迟出现
        属正常——absent/不可观测在窗内重试（窗≤预留 TTL 量级；不固定 sleep
        单样本、不无限等）；**definite mismatch（pid 挂他卡）与目标卡外部
        占用即断**（确定证据不重试）。窗尽未证 → RuntimeError 阻断留证
        （pending）。"""
        sleep_fn = sleep_fn if sleep_fn is not None else time.sleep
        # §3.2 实现票①（Mac 8194160325）：deadline 模式=共享单调窗为唯一
        # 上限（不与 attempts 次数截断混用——1.2s 证据在 2s 窗内不 0.8s
        # 误拒）；每轮 remaining 检查、探测 timeout 与 sleep 按剩余钳；
        # attempts/poll seam 保留（legacy 次数窗）
        window_mode = deadline is not None
        attempt = 0
        last = "无观测"
        while True:
            now = self._monotonic()
            remaining = (deadline - now) if window_mode else None
            if window_mode:
                if remaining <= 0:
                    break                          # 窗尽
                if exit_check is not None and exit_check():
                    # §3.2（8191181818）：等待窗内提前退出立即留证（不空等）
                    raise LaunchEvidenceUnknown(
                        "运行对象已退出——现场证据窗内立即留证"
                        "（不空等）")
                # Mac 8197805886③：exit_check 回调可能耗尽剩余预算——
                # 回调后重算，<=0 即拒（零下一探针，不沿用旧 remaining）
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    break
            elif attempt >= max(1, attempts):
                break
            occ = self._probe_occupancy(
                timeout_s=min(5.0, remaining) if window_mode else 5.0,
                spec=spec)
            if occ is None:
                last = "现场占用不可观测"
            else:
                mine = [row for row in occ if row["pid"] == pid]
                # 整体层 8187195850 + F4 同题独立裁决（覆盖此前票③「目标
                # 行优先」）：mine 全行集校验——任一行 uuid≠声明值即
                # holder_on_undeclared_device 阻断留证。目标行存在不足为
                # 凭：同一进程在他卡闸面即占用者，两处身份判定不得矛盾；
                # 「驱动层不可能持他卡」是假设非证据；多设备需求另审不动
                if mine and any(not device_contract._same_uuid(row.get("uuid"), value)
                        for row in mine):
                    raise LaunchEvidenceUnknown(
                        "holder_on_undeclared_device：现场出现声明外设备"
                        "占用行——阻断留证（不写未经验证的租约）")
                if mine:
                    # 全行==声明值：目标卡上他 PID 占用（他卡不阻断）
                    others = [row["pid"] for row in occ
                              if device_contract._same_uuid(row.get("uuid"), value)
                              and row["pid"] != pid]
                    verdict = device_contract.external_occupancy_verdict(
                        {"compute_pids": others, "managed_pids": [pid]})
                    if verdict != "clear":
                        raise LaunchEvidenceUnknown(
                            f"目标设备存在外部占用（{verdict}）——阻断留证")
                    return                      # 现场证据成立
                last = "本进程未见于 compute-apps（CUDA 上下文未初始化？）"
            attempt += 1
            if window_mode:
                remain2 = deadline - self._monotonic()
                if remain2 <= 0:
                    break
                sleep_fn(min(poll, remain2))
            elif attempt < attempts:
                sleep_fn(poll)
        raise LaunchEvidenceUnknown(
            f"现场证据窗尽未证（{last}）——阻断留证（pending）")

    # ---- 数据面在途/活动记账（S9；mgr 由 server 数据面喂给） ----
    def current_generation(self, engine_id: str) -> int:
        """当前运行实例代（S9b-加2：数据面在所有权门捕获，准入时复核）。"""
        with self._inflight_lock:
            return self._generation.get(engine_id, 1)

    def admission_ready(self, engine_id: str) -> bool:
        """受管对象统一准入口径（Mac 同头票 8195660402①；值域修正票
        8196961084/安全扫描①②）：直路由就绪门/池路由/采集拍/request_begin
        四面同源——「已 commit（entry 在场）+ 完整发布（health 与
        probe_health 值域同源 =="healthy" 且无 pending_reclaim）+ 账本行
        运行租约同代身份证据（state=="lease" ∧ instance_id ∧ generation ∧
        root 全符）」。非受管对象恒 True（legacy/adopt 面不受影响）；
        entry 缺失/候选形/待回收/账本不可读/跨代/跨根/接管一律 False
        （采集拍不开门，reserved+无 entry 也不开门）。"""
        if not self.is_managed_object(engine_id):
            return True
        entry = self.store.read()["engines"].get(engine_id)
        if not isinstance(entry, dict):
            return False                      # reserved+无 entry：未发布
        if entry.get("pending_reclaim") or entry.get("health") != "healthy":
            return False                      # 候选形/待回收/非 healthy
        key = entry.get("device_key")
        if not key:
            return False
        try:
            row = host_leases.lookup(self.lease_state_dir, key)
        except Exception:  # noqa: BLE001 — 账本不可读 fail-closed
            return False
        if not isinstance(row, dict):
            return False
        if row.get("state") != "lease":
            return False                      # 非运行租约不吸流
        if isinstance(row.get("reclaiming"), dict):
            return False                      # 安全扫描③：回收中行 fail-closed
        if row.get("instance_id") != entry.get("instance_id") \
                or row.get("generation") != entry.get("generation") \
                or row.get("root") != str(self.root):
            return False                      # 跨代/跨根/接管 fail-closed
        return True

    def managed_eligibility(self, engine_id: str, spec: dict, *,
                            required_task: str | None = "llm") -> dict:
        """P3（0.1.73）三入口（直连裸名 / local/<alias> / 池）共享的唯一受管资格真值。

        核验维度：
          1) task 分类防串（对所有引擎生效，embedding/rerank 永不入 Chat/Messages）；
          2) 非受管引擎在 task 通过后直接放行（legacy 语义零漂移）；
          3) 受管引擎须同时满足：运行账本在场、admission_ready（已 commit +
             healthy + 无 pending_reclaim + 宿主租约 state==lease 且同 instance_id /
             generation / root）、非 sleeping / switching / draining；
          4) 若声明 verify_served_model 或 managed_adapter，须存在同代同实例且
             state=="matched" 的 model_evidence（换代过期或 mismatch 立即拒绝）。
        """
        task = (spec.get("task") or "llm") if isinstance(spec, dict) else "llm"
        if required_task is not None and task != required_task:
            return {
                "eligible": False,
                "reason": "task_mismatch",
                "task": task,
                "instance_id": None,
                "generation": None,
                "model_evidence_state": None,
            }
        if not is_managed_spec(spec):
            return {
                "eligible": True,
                "reason": None,
                "task": task,
                "instance_id": None,
                "generation": None,
                "model_evidence_state": None,
            }
        entry = self.store.read()["engines"].get(engine_id)
        if not isinstance(entry, dict):
            return {
                "eligible": False,
                "reason": "engine_not_running",
                "task": task,
                "instance_id": None,
                "generation": None,
                "model_evidence_state": None,
            }
        inst_id = entry.get("instance_id")
        entry_gen = entry.get("generation")
        ev = entry.get("model_evidence")
        ev_state = ev.get("state") if isinstance(ev, dict) else None
        if self.store.get_sleeping() == engine_id:
            return {
                "eligible": False,
                "reason": "engine_sleeping",
                "task": task,
                "instance_id": inst_id,
                "generation": entry_gen,
                "model_evidence_state": ev_state,
            }
        if self.switch_target is not None:
            return {
                "eligible": False,
                "reason": "engine_switching",
                "task": task,
                "instance_id": inst_id,
                "generation": entry_gen,
                "model_evidence_state": ev_state,
            }
        with self._inflight_lock:
            if engine_id in self._draining:
                return {
                    "eligible": False,
                    "reason": "engine_draining",
                    "task": task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": ev_state,
                }
        # 声明 device 的受管引擎必须已有实例记录且通过完整租约/代际准入门禁
        if spec.get("device"):
            if not self.is_managed_object(engine_id) or not self.admission_ready(engine_id):
                return {
                    "eligible": False,
                    "reason": "admission_not_ready",
                    "task": task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": ev_state,
                }
        elif not self.admission_ready(engine_id):
            return {
                "eligible": False,
                "reason": "admission_not_ready",
                "task": task,
                "instance_id": inst_id,
                "generation": entry_gen,
                "model_evidence_state": ev_state,
            }
        if spec.get("verify_served_model") or spec.get("managed_adapter"):
            if not isinstance(ev, dict):
                return {
                    "eligible": False,
                    "reason": "model_evidence_missing",
                    "task": task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": None,
                }
            if ev.get("state") != "matched":
                return {
                    "eligible": False,
                    "reason": f"model_evidence_{ev.get('state') or 'invalid'}",
                    "task": task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": ev.get("state"),
                }
            if ev.get("instance_id") != inst_id or ev.get("generation") != entry_gen:
                return {
                    "eligible": False,
                    "reason": "model_evidence_stale",
                    "task": task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": ev.get("state"),
                }
            ev_task = ev.get("task")
            if required_task is not None and isinstance(ev_task, str) and ev_task != required_task:
                return {
                    "eligible": False,
                    "reason": "task_mismatch",
                    "task": ev_task,
                    "instance_id": inst_id,
                    "generation": entry_gen,
                    "model_evidence_state": ev.get("state"),
                }
        return {
            "eligible": True,
            "reason": None,
            "task": task,
            "instance_id": inst_id,
            "generation": entry_gen,
            "model_evidence_state": ev_state,
        }

    def request_begin(self, engine_id: str,
                      expected_generation: int | None = None) -> int | None:
        # §3.2 发布面（F4 钉①+Mac 同源票）：数据面准入走完整
        # admission_ready（与直路由/采集拍/池同源四面一口）——候选/待回收/
        # 非 healthy/账本非运行租约/跨代跨根一律 None→503 local_not_ready
        if not self.admission_ready(engine_id):
            return None
        """占额并返回代际令牌（S9b-4）；draining 中（S9b-3：idle 归还判停
        与 stop 完成之间）→ None——调用方按未就绪处置（池面换候选/直连
        local_not_ready），被拒请求不占额不刷 idle 计时（S9b-2 同口径）。
        S9b-加2：expected_generation（所有权门捕获代）≠ 当前代 → None——
        引擎在门与准入之间换代（停后再启/收编）按未就绪处置；已停代的代际
        不可用直至新 start/adopt 发布新运行时。"""
        with self._inflight_lock:
            if engine_id in self._draining:
                return None
            gen = self._generation.setdefault(engine_id, 1)
            if expected_generation is not None and gen != expected_generation:
                return None  # 门后代际已变：按未就绪处置（重验由下次准入承担）
            self._inflight[engine_id] = self._inflight.get(engine_id, 0) + 1
            self._last_activity[engine_id] = self._clock()
            return gen

    def request_end(self, engine_id: str, token: int | None = None) -> None:
        """释放一次在途；token 与当前代不匹配（S9b-4：引擎换代后旧请求的
        end）→ no-op。token=None 为兼容形态（无条件递减）。"""
        with self._inflight_lock:
            if token is not None and token != self._generation.get(engine_id):
                return  # 旧代请求：计数已随换代清零，不得递减新代
            self._inflight[engine_id] = max(0, self._inflight.get(engine_id, 0) - 1)
            self._last_activity[engine_id] = self._clock()

    def note_activity(self, engine_id: str) -> None:
        with self._inflight_lock:
            self._last_activity[engine_id] = self._clock()

    def inflight_count(self, engine_id: str) -> int:
        with self._inflight_lock:
            return self._inflight.get(engine_id, 0)

    def last_activity(self, engine_id: str) -> float | None:
        with self._inflight_lock:
            return self._last_activity.get(engine_id)

    def _forget_runtime_counters(self, engine_id: str) -> None:
        # 引擎停止即清零（重启后自 started_at 重新起算——F-B 零流量口径）；
        # S9b-4：换代 +1——旧代在途请求的 end 自动 no-op
        with self._inflight_lock:
            self._inflight.pop(engine_id, None)
            self._last_activity.pop(engine_id, None)
            self._generation[engine_id] = self._generation.get(engine_id, 1) + 1
            self._draining.discard(engine_id)  # S9b-3：账目已清，解除改道
        self._health_cache.pop(engine_id, None)  # S7：停止即出健康账

    # ---- 引擎健康快照（S7；EngineHealthMonitor 独立节拍写入） ----
    def note_health(self, engine_id: str, state: str, spec: dict | None = None,
                    generation: int | None = None) -> bool:
        """健康采集节拍写入快照（healthy/starting/unhealthy）；调用方 =
        EngineHealthMonitor 节拍与 start 就绪门播种——绝不逐请求探活。
        S7b-2：观测绑发布时的运行实例代（generation ≠ 当前代 = 迟到发布，
        拒收不覆盖）与探活目标身份（spec 端口 + health 路径）。"""
        with self._inflight_lock:
            current = self._generation.get(engine_id, 1)
            gen = current if generation is None else generation
            if gen != current:
                return False  # 旧代观测：不入账（引擎已重启/换代）
            entry = {"state": state, "ts": self._clock(), "gen": gen}
            if isinstance(spec, dict):
                entry["port"] = spec.get("port")
                entry["health_url"] = spec.get("health_url")
            self._health_cache[engine_id] = entry
            return True

    def cached_health(self, engine_id: str, spec: dict | None = None) -> str | None:
        """快照读（S7b-1 新鲜度 + S7b-2 代际/身份核验）：entry 过期、代际
        不符、或身份（spec 给出时：端口+health 路径）与当前不符 → None
        （not-ready——fail-closed，不放行无凭据观测）。"""
        entry = self._health_cache.get(engine_id)
        if not isinstance(entry, dict):
            return None
        if self._clock() - entry.get("ts", 0) > self.health_ttl_s:
            return None  # 过期观测 = 未观测（F-A：缺失/过期不吸流）
        with self._inflight_lock:
            if entry.get("gen") != self._generation.get(engine_id, 1):
                return None  # 旧代观测
        if spec is not None:
            if entry.get("port") != spec.get("port") or \
                    entry.get("health_url") != spec.get("health_url"):
                return None  # 探活目标身份与当前 spec 不符
        return entry.get("state")

    def docker_published_ports(self, engine_id: str, spec: dict,
                               timeout: float = _DOCKER_CMD_TIMEOUT_S) -> set | None:
        """S7b-3：docker 形态容器实际发布端口（{"<port>/tcp"} 集）；
        不可核验（解析失败/无映射）→ None（调用方跳过 HTTP 探测记
        not-ready）。timeout 由调用方按剩余预算钳制（S7b-4）。"""
        r = self._docker(["docker", "inspect", "--format",
                          "{{json .NetworkSettings.Ports}}",
                          _container_name(engine_id)], timeout=timeout)
        if r is None or getattr(r, "returncode", 1) != 0:
            return None
        try:
            ports = json.loads(r.stdout)
            out = set()
            for key, bindings in (ports or {}).items():
                if bindings:
                    out.add(key)
            return out or None
        except (ValueError, AttributeError):
            return None

    # ---- 分类 ----
    def classify(self, engine_id: str, spec: dict) -> tuple[str, int | None]:
        """→ ("owned"|"foreign"|"stopped", pid_or_owner)。探针失败抛 ProbeError。
        纯读（评审 F1）：不做账本清理写副作用——view/推理/derive 并发调用本方法，
        写副作用会在 start 就绪窗内误清在途账本 → 慢启动引擎降级 foreign 不可管理。
        清理职责归 stop（本就清账本）与 reconcile（cleared_stale_ledger）。
        S4：docker 形态走 `docker inspect` 按容器名三态（running→owned /
        名存非 running→stopped / 端口被非 AF 持有→foreign）——归属边界是
        af-<engine_id> 名空间（红线），不按账本 pid。"""
        if spec.get("type") == "docker":
            return self._classify_docker(engine_id, spec)
        port = spec["port"]
        entry = self.store.read()["engines"].get(engine_id)
        owner = port_owner(port)
        if entry and pid_alive(entry.get("pid")) and owner == entry.get("pid"):
            return "owned", entry["pid"]
        if owner is not None:
            return "foreign", owner
        return "stopped", None

    # ---- docker 容器形态（块9 O3 S4；5b T2 收编） ----
    def _docker(self, argv: list[str], *, timeout: int | None = _DOCKER_CMD_TIMEOUT_S):
        """有界 docker CLI 调用；CLI 缺失/超时 → DockerUnavailable（B5-15
        fail-visible，不重试）。非零退出按调用方语义处置（run→StartFailed（F-C）、
        inspect→对象三态、stop→docker_stop_failed），不在此处吞并。"""
        try:
            return self._runner(argv, capture_output=True, text=True,
                                timeout=timeout)
        except FileNotFoundError as exc:
            raise DockerUnavailable(f"docker CLI 缺失（{argv[0]}）") from exc
        except subprocess.SubprocessError as exc:
            raise DockerUnavailable(f"docker 调用失败（{' '.join(argv[:2])}）: "
                                    f"{exc}") from exc

    def _docker_alive(self) -> None:
        """daemon 可达性门（管理操作前）；不可达 → DockerUnavailable。"""
        r = self._docker(["docker", "version", "--format",
                          "{{.Server.Version}}"])
        if getattr(r, "returncode", 1) != 0:
            raise DockerUnavailable("docker daemon 不可达："
                                    f"{(r.stderr or '').strip()[:300]}")

    def inspect_preset_labels(self, engine_id: str) -> dict[str, str | None]:
        """只读读取受管容器的 af.preset_id 与 af.preset_fingerprint 标签（PR #271 零猜测漂移检测）。
        容器不存在或 docker 不可达时返回双 None，绝不抛异常。"""
        out: dict[str, str | None] = {"preset_id": None, "preset_fingerprint": None}
        try:
            r = self._docker(["docker", "inspect", "--format",
                              "{{json .Config.Labels}}", _container_name(engine_id)])
            if getattr(r, "returncode", 1) != 0:
                return out
            labels = json.loads(r.stdout or "{}")
            if isinstance(labels, dict):
                pid = labels.get("af.preset_id")
                fp = labels.get("af.preset_fingerprint")
                if isinstance(pid, str) and pid.strip():
                    out["preset_id"] = pid.strip()
                if isinstance(fp, str) and fp.strip():
                    out["preset_fingerprint"] = fp.strip()
        except Exception:  # noqa: BLE001 — 只读观测面永不拖垮状态查询
            pass
        return out

    def _docker_inspect_running(self, name: str) -> bool | None:
        """容器按名三态查询：True=running / False=存在非 running /
        None=名不存在。daemon 不可用 → DockerUnavailable。8209308884②：
        形状严格——`{}`/`Running:null` 等非显式布尔=退场不可判定
        （ProbeError fail-closed），不得解释为 False。"""
        r = self._docker(["docker", "inspect", "--format",
                          "{{json .State}}", name])
        if getattr(r, "returncode", 1) != 0:
            # 「对象不存在」按小写匹配：旧版 stderr「Error: No such object: …」、
            # docker 29.x 起「error: no such object: …」——大小写漂移不得误判
            # docker_unavailable（S10 隔离 docker e2e @docker 29.1.3 实证）
            if "no such object" in (r.stderr or "").lower():
                return None
            raise DockerUnavailable(f"docker inspect 失败（exit={r.returncode}）："
                                    f"{(r.stderr or '').strip()[:300]}")
        try:
            state = json.loads(r.stdout)
        except (ValueError, AttributeError) as exc:
            raise ProbeError(f"docker inspect 输出不可解析: {exc}") from exc
        if not isinstance(state, dict) \
                or not isinstance(state.get("Running"), bool):
            raise ProbeError("docker inspect State 形状畸形"
                             "（Running 非显式布尔）——退场不可判定")
        return state["Running"]

    def _docker_exit_verdict(self, cid: str, rec: dict, spec: dict,
                             device_value, *, allow_missing: bool) -> str:
        """stop/reconcile 共享退场判据（8209308884②：两入口同一按完整
        CID 的退出/同代身份面）——inspect 全载荷（按 cid 寻址）→ State
        dict/Running 显式布尔形状核 → 四元组身份核（require_running=False，
        Id/af.instance/generation/HostPort/DeviceRequests）。返回
        "exited"/"running"；inspect 不可读→ProbeError；形状/身份不符→
        ValueError（调用方保留租约/defer）。allow_missing（已核退场确认
        收据在案时）：对象不存在=已移除的已核停机容器按退场一致性处理。"""
        ins = self._docker(["docker", "inspect", "--format",
                            "{{json .}}", cid])
        if getattr(ins, "returncode", 1) != 0:
            if allow_missing and "no such object" \
                    in (ins.stderr or "").lower():
                return "exited"
            raise ProbeError("容器 inspect 不可读——退场不可判定")
        try:
            data = json.loads(ins.stdout or "{}")
        except ValueError as exc:
            raise ValueError("容器 inspect 输出畸形") from exc
        if not isinstance(data, dict) \
                or not isinstance(data.get("State"), dict):
            raise ValueError("容器 inspect State 缺失")
        running = data["State"].get("Running")
        if running is not True and running is not False:
            raise ValueError("Running 非显式布尔——退场不可判定")
        _inspect_payload_verify(
            data, cid=cid, expect_instance=rec["instance_id"],
            expect_generation=rec["generation"], host_port=spec["port"],
            container_port=_container_port_of(spec),
            device_value=device_value, require_running=False)
        return "running" if running is True else "exited"

    def _docker_container_id(self, name: str) -> str:
        r = self._docker(["docker", "inspect", "--format", "{{.Id}}", name])
        return (r.stdout or "").strip()

    def _classify_docker(self, engine_id: str, spec: dict) -> tuple[str, str | None]:
        running = self._docker_inspect_running(_container_name(engine_id))
        if running:
            return "owned", _container_name(engine_id)
        if running is False:
            return "stopped", None
        owner = port_owner(spec["port"])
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
            # R4b 声明选入（F4 相容读法）：spec.device 声明在 → 受管发射链
            # （selector 贯穿+实例身份+资源租约，reserve/commit 同键）；无声明
            # → legacy 路径逐字不变（gpu_role/--gpus all 不动、零租约行）；
            # 声明畸形/映射缺证/重名 → 拒发射（StartFailed 族，零 spawn 零账）。
            dev = device_contract.spec_device_key(
                spec, runner=self.device_runner, platform=self._platform)
            if dev["reason"] not in ("no_device_declaration", "declared_uuid",
                                     "declared_index_resolved",
                                     "declared_unified_memory"):
                raise StartFailed(
                    f"设备声明不可用（{dev['reason']}）——拒发射")
            if dev["key"] is not None:
                if dev["key"] == device_contract.UNIFIED_MEMORY_DOMAIN:
                    return self._start_managed_darwin(engine_id, spec, dev)
                return self._start_managed(engine_id, spec, dev)
            if spec.get("type") == "docker":
                return self._start_docker(engine_id, spec)  # 锁内（RLock 重入面同 switch）
            # 块11 O5 缺口4（S4）：params 占位符替换在发射沿生效——改 params
            # 不打断在途流，下次 start 才传导（声明≠运行值契约同向）。
            argv = resolve_launch_argv(spec["launch"]["argv"], spec.get("params"))
            env = {**os.environ, **spec["launch"].get("env", {})}
            log_dir = self.root / "logs" / "engines"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / f"{engine_id}.log"
            with open(log_file, "ab") as logf:
                proc = subprocess.Popen(
                    argv, env=env, stdout=logf, stderr=subprocess.STDOUT,
                    start_new_session=True)
            entry = {"pid": proc.pid, "port": spec["port"], "started_at": _now(),
                     "spec_fp": _spec_fp(spec)}  # Q04 D2 写点①：进程形态
            self.store.set_engine(engine_id, entry)
            try:
                self._wait_ready(engine_id, spec, proc)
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
            health = self.probe_health(spec)
            # S7：启动即播种健康快照（S7b-2：绑 spec 身份与当前代）
            self.note_health(engine_id, health, spec=spec)
            return {"status": "started", "pid": proc.pid, "port": spec["port"],
                    "health": health}

    def _commit_gate(self, c: dict) -> bool:
        """补充票②A（8195600399）+Mac 同头票 8195660402/整体层小注 A·B：
        锁内有界单样本终检重核——锁等待窗内 holder 更替/端口接管/同卡
        外部占用/绑定或身份变化出现仍晋升的屏障。host_leases.commit 持锁
        内、晋升前调用；单样本、逐项有界（remaining<=0 即拒不设下限反扩），
        任一失败=失败关闭（不晋升，行转 pending_verify 留 holder）。探测
        异常一律失败关闭。"""
        deadline = c.get("deadline")
        try:
            if deadline is None or self._monotonic() >= float(deadline):
                return False          # 迟到 commit 不晋升（恰到期 >= 拒）
            remaining = min(5.0, float(deadline) - self._monotonic())
            if remaining <= 0:
                return False          # 不设下限反扩（阻塞前重算）
            proc = c.get("proc")
            holder = c.get("holder")
            pid = c.get("pid") or (proc.pid if proc is not None else None)
            if proc is not None:
                # 进程形：holder 存活+双核一致+端口归属
                if proc.poll() is not None:
                    return False
                if holder and self._stat_reader(proc.pid) != \
                        holder.get("start_time"):
                    return False
                if port_owner(c.get("port")) != proc.pid:
                    return False
            elif c.get("container_name"):
                # docker 形：完整同代 inspect 共享核（Id/实例代标签/
                # DeviceRequests/HostPort）+holder 双核——终检后同名替换/
                # 绑定变化不晋升（屏障）
                ins = self._docker(["docker", "inspect", "--format",
                                    "{{json .}}", c["container_name"]],
                                   timeout=remaining)
                if getattr(ins, "returncode", 1) != 0:
                    return False
                rec = c.get("rec") or {}
                pid = _inspect_payload_verify(
                    json.loads(ins.stdout or "{}"),
                    cid=c.get("container_id"),
                    expect_instance=rec.get("instance_id"),
                    expect_generation=rec.get("generation"),
                    host_port=c.get("port"),
                    container_port=c.get("container_port"),
                    device_value=c.get("device_value"))
                # Mac 8197805886②：pid 与 start_time 双值各自一致——
                # 同 tick 异 PID（start_time 同值）不晋升
                if holder and (pid != holder.get("pid")
                               or (pid and self._stat_reader(pid)
                                   != holder.get("start_time"))):
                    return False
            else:
                return False          # 未知形 fail-closed
            if c.get("resource_key") == device_contract.UNIFIED_MEMORY_DOMAIN:
                if not pid:
                    return False
                peak = c.get("peak_memory_bytes")
                if not isinstance(peak, int) or peak <= 0:
                    return False
                bv = device_contract.darwin_budget_verdict(
                    self._darwin_host_profile(), peak)
                if not bv.get("allowed"):
                    return False
                if self._monotonic() >= float(deadline):
                    return False
                return True
            if not pid or not c.get("device_value"):
                return False
            # 现场单样本（有界；与 onsite 判定同构——他卡行不阻断）：
            # holder 行集全在声明卡+目标卡无他 PID（锁等待窗内抢占）
            remaining = float(deadline) - self._monotonic()   # 阻塞前重算
            if remaining <= 0:
                return False
            occ = self._normalized_occupancy(
                self._probe_occupancy(timeout_s=min(2.0, remaining),
                                      spec=c.get("spec")))
            if occ is None:
                return False
            value = c["device_value"]
            mine_rows = [row for row in occ if row.get("pid") == pid]
            if not mine_rows:
                return False          # 现场占用不在本 holder
            if any(not device_contract._same_uuid(row.get("uuid"), value)
                   for row in mine_rows):
                return False          # holder_on_undeclared_device
            if any(row.get("pid") != pid for row in occ
                   if device_contract._same_uuid(row.get("uuid"), value)):
                return False          # 同卡他 PID 出现（锁等待窗内抢占）
            if self._monotonic() >= float(deadline):
                return False          # 末次复查：恰到期/超窗不晋升
            return True
        except Exception:  # noqa: BLE001 — 锁内任何异常=失败关闭
            return False

    # ---- R4c-b §3.1 可恢复回收事务（收据三态） ----

    @staticmethod
    def _target_card_free(occ_rows, key: str) -> bool | None:
        """共享目标卡资源判定——纯面下沉 device_contract.target_card_free
        （⑥轮：reclaim_txn 完成入口与 engines 预检共享单点）。"""
        return device_contract.target_card_free(occ_rows, key)

    def _reclaim_receipt_path(self, engine_id: str) -> "Path":
        # 安全扫描⑦：收据独立目录（与实例记录分离，防文件名碰撞）
        return self.root / "data" / "engine-instances" / "receipts" \
            / f"{engine_id}.reclaim.json"

    def _read_reclaim_receipt(self, engine_id: str) -> dict | None:
        """文件收据副本读（行内 reclaim_receipt 为权威；本副本供 entry
        摘除后 resource_key 定位恢复）。三态：None=不存在；损坏/不可读/
        有效 JSON 非对象=不可用作证据。"""
        try:
            with open(self._reclaim_receipt_path(engine_id),
                      encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                # 8207054716⑥：有效 JSON 非 dict 同样判不可读（损坏≠missing
                # ——不得当无收据参与分类）
                raise _ReceiptUnusable(
                    "回收收据形状非法（有效 JSON 非对象）——不可读阻断不猜")
            return data
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise _ReceiptUnusable(
                f"回收收据损坏/不可读——阻断不猜零信号（{exc}）") from exc

    def _write_reclaim_receipt(self, engine_id: str, receipt: dict) -> None:
        path = self._reclaim_receipt_path(engine_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(receipt, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _managed_reclaim_stop(self, engine_id: str, spec: dict, entry: dict,
                              actor: str, action: str = "stop") -> dict:
        """R4c-b §3.1 受管 stop 全序（调用方持锁）：identity 先验→CAS
        reclaiming→首次信号（仅首次，收据三态）→退场双核→资源 ≥2 异源→
        identity 现核→收据 confirmed→账面→物理删最后。任一未成立=保留
        阻断（pending_reclaim 409；标记+收据在=恢复面）。实例记录/device
        声明保留（正常 stop≠弃权）。"""
        inst_path = str(self.root / "data" / "engine-instances"
                        / f"{engine_id}.json")
        try:
            rec = launch_txn.load_instance_record(inst_path)
        except launch_txn.InstanceRecordUnusable as exc:
            raise EngineOpError(
                f"受管对象实例记录不可读——阻断不猜（{exc}）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        if rec is None:
            raise EngineOpError(
                "受管对象实例记录缺失——阻断不猜（R4c-b 面不处置无身份对象）",
                code=PENDING_RECLAIM_CODE, http=409)
        # 扫描①：文件收据损坏≠missing——零写零信号阻断
        try:
            file_receipt = self._read_reclaim_receipt(engine_id)
        except _ReceiptUnusable as exc:
            raise EngineOpError(str(exc),
                                code=PENDING_RECLAIM_CODE, http=409) from exc
        key = entry.get("device_key") if isinstance(entry, dict) else None
        row = None
        if not key:
            # 完成态重入（整体层 8205700450② + 8207054716②）：entry 摘除后
            # 定位链=**实例记录 resource_key**（reserve 起必持久）→文件收据
            # resource_key——行确不存在+confirmed 同代→already；行在→恢复
            # 路径（不凭收据推断完成）；跨代收据→阻断不猜
            rk = rec.get("resource_key")
            if not (isinstance(rk, str) and rk):
                rk = (file_receipt or {}).get("resource_key")
            row2 = host_leases.lookup(self.lease_state_dir, rk) \
                if isinstance(rk, str) and rk else None
            if row2 is not None:
                # ⑥轮（8211658691①）：同代行在=恢复优先——完成标记/收据
                # 只是定位信号，账面先落定不等于租约已删；不凭标记跳过
                # 恢复（uninstall 亦不得据此推进 removed）
                entry = {}                # 无 entry 恢复定位（行内证据续核）
                key = rk
                row = row2
            elif isinstance(file_receipt, dict) \
                    and file_receipt.get("attempt") == "confirmed_exit" \
                    and file_receipt.get("instance_id") \
                    == rec.get("instance_id") \
                    and file_receipt.get("generation") \
                    == rec.get("generation"):
                return {"status": "already_stopped"}
            elif isinstance(rec.get("reclaim_completed"), dict) \
                    and rec["reclaim_completed"].get("instance_id") \
                    == rec.get("instance_id") \
                    and rec["reclaim_completed"].get("generation") \
                    == rec.get("generation"):
                # 已终面：确认无本代租约行才报完成
                return {"status": "already_stopped"}
            else:
                raise EngineOpError(
                    "受管对象无 device_key 且无同代完成收据——阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409)
        if row is None:
            row = host_leases.lookup(self.lease_state_dir, key)
        if not isinstance(row, dict) or row.get("state") not in (
                "lease", "pending_verify"):
            raise EngineOpError(
                "受管对象无运行/待核验租约行——阻断不猜",
                code=PENDING_RECLAIM_CODE, http=409)
        # identity 先验（§3.3 同代漂移防；扫描②：全前置到信号前）——
        # 记录 vs 行 vs spec 端口 vs entry 面（generation/instance/spec_fp）
        if (row.get("instance_id") != rec.get("instance_id")
                or row.get("generation") != rec.get("generation")
                or row.get("port") != spec.get("port")):
            raise EngineOpError(
                "受管对象身份漂移（记录/行/声明不一致）——阻断不猜，"
                "零信号（防误回收新代）",
                code=PENDING_RECLAIM_CODE, http=409)
        if isinstance(entry, dict) and entry:
            if (entry.get("generation") != rec.get("generation")
                    or entry.get("instance_id") != rec.get("instance_id")
                    or entry.get("spec_fp")
                    != rec.get("config_fingerprint")):
                raise EngineOpError(
                    "受管对象 entry 身份/指纹漂移——信号前阻断零信号",
                    code=PENDING_RECLAIM_CODE, http=409)
        # ⑥安全复核：本次声明规范化指纹**恒重算**（陈旧 entry 存量不得
        # 替代现声明核验）——与记录面不一致=声明漂移，零信号零写
        dev_res = device_contract.spec_device_key(
            spec, runner=self.device_runner, platform=self._platform)
        spec_fp_now = launch_txn.canonical_fingerprint(
            {**spec, "device": dev_res["normalized"]}) \
            if dev_res.get("normalized") else None
        if (not spec_fp_now
                or spec_fp_now != rec.get("config_fingerprint")
                or (isinstance(entry, dict) and entry
                    and entry.get("spec_fp")
                    and entry["spec_fp"] != spec_fp_now)):
            raise EngineOpError(
                "受管对象声明规范化指纹与记录/entry 不一致——零信号阻断不猜",
                code=PENDING_RECLAIM_CODE, http=409)
        # CAS：reclaiming 标记（同代重入幂等；他代/并发=冲突零写）
        try:
            mr = host_leases.mark_reclaiming(
                self.lease_state_dir, resource_key=key, root=str(self.root),
                instance_id=rec["instance_id"],
                generation=rec["generation"], actor=actor, clock=self._clock)
        except host_leases.LeaseConflict as exc:
            raise EngineOpError(
                f"受管回收 CAS 冲突——保留阻断零写（{exc}）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        # 8209308884①：本事务**持有的 mark**（claim 时捕获）——完成段
        # release 用它做全等核，不得完成时重读最新 mark 充当先前持有标记
        mark_held = dict(row.get("reclaiming") or {})
        if isinstance(mr, dict) and isinstance(mr.get("mark"), dict):
            mark_held = dict(mr["mark"])
        # 收据三态（权威=行内持久收据；文件副本供 entry 摘后定位）
        signal_cid = None
        receipt = row.get("reclaim_receipt") or {}
        if (receipt.get("instance_id") != rec.get("instance_id")
                or receipt.get("generation") != rec.get("generation")):
            receipt = {}                  # 跨代/异身份收据=无效（按未发）
        attempt = receipt.get("attempt")
        if attempt not in ("sent", "confirmed_exit"):
            # 1B（8205700450①B）：**全部前置守卫先于 sent**——guard 失败
            # =not_sent（行内无收据），零信号零收据
            holder = row.get("holder") if isinstance(row.get("holder"),
                                                     dict) else {}
            if spec.get("type") != "docker" and (
                    not holder or holder.get("pid") != entry.get("pid")):
                raise EngineOpError(
                    "受管回收：entry 与行内 holder 不符——零信号阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409)
            signal_cid = None
            if spec.get("type") == "docker":
                # 安全扫描②+整体层③+8209308884②：信号前 inspect 全证据
                # 核，按**持久期望 cid**（entry→记录）寻址；目标 uuid 按
                # 声明→记录 resource_key 派生（entry 缺失恢复面同核）
                self._docker_alive()
                expect_cid = entry.get("container_id") \
                    if isinstance(entry, dict) and entry else None
                if not expect_cid:
                    expect_cid = rec.get("container_id")
                if not (isinstance(expect_cid, str) and expect_cid):
                    raise EngineOpError(
                        "受管回收：无 persisted expected container_id"
                        "——零信号阻断不猜",
                        code=PENDING_RECLAIM_CODE, http=409)
                ins = self._docker(["docker", "inspect", "--format",
                                    "{{json .}}", expect_cid])
                if getattr(ins, "returncode", 1) != 0:
                    raise EngineOpError(
                        "受管回收：容器 inspect 不可读——零信号阻断",
                        code=PENDING_RECLAIM_CODE, http=409)
                decl = entry.get("device_declared") \
                    if isinstance(entry, dict) and entry else {}
                device_value = decl.get("uuid") \
                    or device_contract.selector_value(key)
                try:
                    _inspect_payload_verify(
                        json.loads(ins.stdout or "{}"),
                        cid=expect_cid,
                        expect_instance=rec["instance_id"],
                        expect_generation=rec["generation"],
                        host_port=spec["port"],
                        container_port=_container_port_of(spec),
                        device_value=device_value)
                except ValueError as exc:
                    raise EngineOpError(
                        f"受管回收：容器同代证据不符（{exc}）——零信号阻断",
                        code=PENDING_RECLAIM_CODE, http=409) from exc
                signal_cid = expect_cid
            else:
                hv_pre = device_contract.holder_verdict(
                    entry.get("pid"), holder.get("start_time"),
                    stat_reader=self._stat_reader)
                if hv_pre != "alive":
                    raise EngineOpError(
                        f"受管回收：信号前 holder 双核非 alive（{hv_pre}）"
                        "——零信号阻断不猜",
                        code=PENDING_RECLAIM_CODE, http=409)
            # 1A（8205700450①A）+F4 同票①：信号唯一领取+sent 同一锁内
            # **原子事务**（claim_and_persist 单次落盘——无「领取在而收据
            # 缺」卡死行）；非 owner 只恢复核不发信号
            owner_token = f"{actor}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
            receipt = {"instance_id": rec["instance_id"],
                       "generation": rec["generation"], "action": action,
                       "attempt": "sent", "actor": actor,
                       "resource_key": key, "ts": self._clock()}
            cl = host_leases.claim_and_persist(
                self.lease_state_dir, resource_key=key, owner=owner_token,
                root=str(self.root), instance_id=rec["instance_id"],
                generation=rec["generation"], receipt=receipt,
                clock=self._clock)
            if not cl.get("claimed"):
                raise EngineOpError(
                    f"受管回收：信号已被他人领取（{cl.get('owner')}）——"
                    "本面只恢复核不发信号",
                    code=PENDING_RECLAIM_CODE, http=409)
            receipt = cl["receipt"]           # 行内持久形（内嵌 signal_owner）
            if isinstance(cl.get("mark"), dict):
                mark_held = dict(cl["mark"])  # 领取后持有形（含 owner）
            try:
                self._write_reclaim_receipt(engine_id, receipt)
            except OSError:
                pass                      # 文件副本尽力（行内为权威）
            if spec.get("type") == "docker":
                r = self._docker(["docker", "stop", "-t", "10", signal_cid],
                                 timeout=_DOCKER_STOP_TIMEOUT_S)
                if r.returncode != 0:
                    # stop 失败=结果不明（可能已部分生效）——sent 保留走
                    # 恢复面（不撤不改不重发）
                    raise EngineOpError(
                        f"docker stop 失败（exit={r.returncode}）："
                        f"{(r.stderr or '').strip()[:300]}",
                        code="docker_stop_failed", http=502)
            else:
                pid = entry.get("pid")
                # 推送扫描②：信号前最后双核（claim/persist 往返后的
                # TOCTOU 闭合——start_time 不符/PID 复用即 abort 零信号）。
                # 8207054716③1B：此处 guard 失败=**确定未发信号**（信号
                # 只在其后发出）——撤 sent 为 not_sent+释放 claim，不留
                # sent 残留；sent 后进程真崩溃才属结果不明（恢复面不重发）
                hv_final = device_contract.holder_verdict(
                    pid, holder.get("start_time"),
                    stat_reader=self._stat_reader)
                if hv_final != "alive":
                    rt = host_leases.retract_signal(
                        self.lease_state_dir, resource_key=key,
                        owner=owner_token, root=str(self.root),
                        instance_id=rec["instance_id"],
                        generation=rec["generation"], clock=self._clock)
                    if not rt.get("retracted"):
                        raise EngineOpError(
                            f"受管回收：信号临界区前 holder 双核非 alive"
                            f"（{hv_final}）且撤销未完成（{rt.get('reason')}"
                            "）——保留阻断（恢复面重核）",
                            code=PENDING_RECLAIM_CODE, http=409)
                    raise EngineOpError(
                        f"受管回收：信号临界区前 holder 双核非 alive"
                        f"（{hv_final}）——已撤为 not_sent+释放 claim，"
                        "零信号（恢复面重核）",
                        code=PENDING_RECLAIM_CODE, http=409)
                if pid and pid_alive(pid):
                    self._kill_process_group(pid, grace=10)
        elif attempt == "sent":
            receipt = {**receipt}     # 不重发不补发（恢复重核退场）
        # 退场双核现核（8207054716④+8209308884②：docker 与 reconcile 共用
        # 同一按完整 CID 的退出/同代身份判据——链 signal_cid→entry→记录
        # 持久 cid；形状严格（Running 显式布尔）+四元组核，畸形=保留租约；
        # confirmed 在案时对象不存在=已核停机容器已移除的一致态）
        rm_cid = None
        if spec.get("type") == "docker":
            exit_cid = signal_cid
            if not exit_cid and isinstance(entry, dict) and entry:
                exit_cid = entry.get("container_id")
            if not exit_cid:
                exit_cid = rec.get("container_id")
            if not (isinstance(exit_cid, str) and exit_cid):
                raise EngineOpError(
                    "受管回收：无已核 container_id——退场核阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409)
            decl = entry.get("device_declared") \
                if isinstance(entry, dict) and entry else {}
            device_value = decl.get("uuid") \
                or device_contract.selector_value(key)
            try:
                verdict = self._docker_exit_verdict(
                    exit_cid, rec, spec, device_value,
                    allow_missing=(attempt == "confirmed_exit"))
            except ProbeError as exc:
                raise EngineOpError(
                    f"受管回收：退场证据不可读（{exc}）——保留租约阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409) from exc
            except ValueError as exc:
                raise EngineOpError(
                    f"受管回收：退场证据/身份不符（{exc}）——保留租约阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409) from exc
            exited = verdict == "exited"
        else:
            holder = row.get("holder") if isinstance(row.get("holder"),
                                                     dict) else {}
            hv = device_contract.holder_verdict(
                holder.get("pid") or entry.get("pid"),
                holder.get("start_time"),
                stat_reader=self._stat_reader)
            exited = hv == "exited"
        if not exited:
            raise EngineOpError(
                "受管回收：信号已发、退场未证——保留阻断（恢复面重核，"
                "不重发信号）",
                code=PENDING_RECLAIM_CODE, http=409)
        # 资源核（≥2 异源；同源 reader 现采；Darwin 统一内存走 footprint+pgid+port，
        # Linux GPU 走共享目标卡判定——他卡行不阻断，本卡行/不可观测/声明卡非法阻断）
        try:
            po = port_owner(spec["port"])
        except Exception:  # noqa: BLE001 — 探测异常=未知
            po = "probe-failed"
        port_free = po is None
        if key == device_contract.UNIFIED_MEMORY_DOMAIN:
            h_pid = (row.get("holder") or {}).get("pid") \
                or (entry or {}).get("pid")
            rel = device_contract.darwin_process_release_verdict(
                h_pid, runner=self.device_runner)
            if rel.get("released") is None:
                raise EngineOpError(
                    "受管回收：Darwin 统一内存释放观测不可判定——阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409)
            avail = device_contract.resource_available_verdict([
                {"source": "darwin_footprint",
                 "free": rel.get("footprint_clear")},
                {"source": "darwin_pgid", "free": rel.get("pgid_clear")},
                {"source": "port_check", "free": port_free}])
        else:
            try:
                occ = self._probe_occupancy(spec=spec)
                occ_rows = occ if isinstance(occ, list) else None
            except Exception:  # noqa: BLE001 — 采集异常=观测失败
                occ_rows = None
            occ_free = self._target_card_free(occ_rows, key)
            if occ_free is None:
                raise EngineOpError(
                    "受管回收：目标卡资源不可判定——阻断不猜",
                    code=PENDING_RECLAIM_CODE, http=409)
            avail = device_contract.resource_available_verdict([
                {"source": "compute_apps", "free": occ_free},
                {"source": "port_check", "free": port_free}])
        if avail != "available":
            raise EngineOpError(
                f"受管回收：退场已证但资源未释放/不可观测（{avail}）——"
                "保留阻断（恢复面重核）",
                code=PENDING_RECLAIM_CODE, http=409)
        # identity 现核（三面同代：entry/记录/行；entry 摘除的恢复定位
        # 路径=行/记录/持久收据三核已足，entry 面跳过）
        if entry and (entry.get("generation") != rec.get("generation")
                      or entry.get("instance_id") != rec.get("instance_id")
                      or entry.get("spec_fp")
                      != rec.get("config_fingerprint")):
            raise EngineOpError(
                "受管回收：现场身份三面不一致——阻断不猜（零删行）",
                code=PENDING_RECLAIM_CODE, http=409)
        # 收据 confirmed（行内持久）→ 移除已核停机容器 → 账面 → 物理删
        # 最后（共享完成段；release 失败=409 恢复重试——不误报完成，行在
        # 可定位）。8209308884①：release 用**claim 时捕获的 mark**（完成时
        # 重读最新 mark 充当持有标记=全等核失效）
        receipt = {**receipt, "action": action, "actor": actor,
                   "resource_key": key}
        if not self._finish_reclaim_transaction(engine_id, key, rec, row,
                                                actor=actor,
                                                receipt=receipt,
                                                mark_held=mark_held,
                                                spec=spec, entry=entry,
                                                attempt=attempt):
            raise EngineOpError(
                "受管回收：租约解除未完成——收据在，恢复面完成账面",
                code=PENDING_RECLAIM_CODE, http=409)
        return {"status": "stopped"}

    def _finish_reclaim_transaction(self, engine_id: str, key: str,
                                    rec: dict, row: dict, actor: str,
                                    receipt: dict, mark_held: dict,
                                    spec: dict, entry: dict | None,
                                    attempt: str | None) -> bool:
        """R4c-b §3.1 完成段（恢复/收口共享）——⑥轮（8210729022②/F4⑥）：
        全部经唯一受约束事务入口（reclaim_txn.reclaim_completion）——注入
        **原始读器**（stat/occupancy/port/docker/record/entry/receipt_file），
        入口锁内以当前行**自跑**退场/资源/同代身份核验（不消费调用方布尔
        verdict）；容器阶段 rm 后**事后 inspect 验缺席**；账面回调执行后
        以 record/entry/副本读器核对持久化结果（不只认布尔返回）——任何
        未落定=保留阻断不删行；物理删行最后。本方法在拒绝路径零副作用。"""
        inst_path = str(self.root / "data" / "engine-instances"
                        / f"{engine_id}.json")
        is_docker = spec.get("type") == "docker"
        decl = (entry or {}).get("device_declared") or {}
        device_value = decl.get("uuid") \
            or device_contract.selector_value(key)
        container_id = (entry or {}).get("container_id") \
            or rec.get("container_id")
        # ⑥安全复核（完成面）：持久形 docker 而声明非 docker=形态漂移
        # 拒绝（exited holder 不得绕过容器形态核验）；声明指纹已在 stop
        # 预检恒重算核过（漂移零信号），此处不再用 entry 存量替代
        persisted_docker = bool((entry or {}).get("container_id")
                                or rec.get("container_id"))
        if persisted_docker and not is_docker:
            return False
        # 声明指纹恒重算（reconcile 直达完成面同核）：与记录/entry 双核
        dev_res = device_contract.spec_device_key(
            spec, runner=self.device_runner, platform=self._platform)
        spec_fp_now = launch_txn.canonical_fingerprint(
            {**spec, "device": dev_res["normalized"]}) \
            if dev_res.get("normalized") else None
        if (not spec_fp_now
                or spec_fp_now != rec.get("config_fingerprint")
                or (entry and entry.get("spec_fp")
                    and entry["spec_fp"] != spec_fp_now)):
            return False

        def ledger_stage(final_receipt: dict) -> bool:
            try:
                self._write_reclaim_receipt(engine_id, final_receipt)
            except OSError:
                return False              # 8207054716②：副本失败不进摘除
            try:
                launch_txn.save_instance_record(
                    inst_path, {**rec, "reclaim_completed": final_receipt,
                                "updated_at": self._clock()})
            except OSError:
                return False
            self.store.set_engine(engine_id, None)
            self._forget_runtime_counters(engine_id)
            if self.store.get_sleeping() == engine_id:
                self.store.set_sleeping(None)
            return True

        r = reclaim_txn.reclaim_completion(
            self.lease_state_dir, resource_key=key, root=str(self.root),
            instance_id=rec["instance_id"], generation=rec["generation"],
            mark=dict(mark_held or {}), receipt=receipt,
            readers={"stat": self._stat_reader,
                     "occupancy": lambda: self._probe_occupancy(spec=spec),
                     "darwin_release": lambda pid_: (
                         device_contract.darwin_process_release_verdict(
                             pid_, runner=self.device_runner)),
                     "port": port_owner,
                     "docker": self._docker if is_docker else None,
                     "record": lambda: launch_txn.load_instance_record(
                         inst_path),
                     "entry": lambda: self.store.read()["engines"].get(
                         engine_id),
                     "receipt_file": lambda: self._read_reclaim_receipt(
                         engine_id)},
            completion={"form": "docker" if is_docker else "process",
                        "port": spec["port"],
                        "container_port": _container_port_of(spec)
                        if is_docker else None,
                        "device_value": device_value,
                        "container_id": container_id,
                        "spec_fp": spec_fp_now},
            stages={"ledger": ledger_stage},
            clock=self._clock)
        if bool(r.get("released")):
            # 0.1.72 P2：确认退场回收后原子清理 AtlasInfer 临时 0600 令牌配置文件
            readiness.cleanup_atlasinfer_config_file(self.root, rec["instance_id"])
            return True
        return False

    def _managed_reclaim_reconcile(self, engine_id: str, spec: dict,
                                   entry: dict | None) -> list[str]:
        """R4c-b §3 reconcile 受管面（调用方持锁；整体层 8205700450②③⑤
        返修）：恢复定位（entry key 或**持久收据 resource_key**——post-spawn
        无 entry pending_verify 亦恢复不归 orphan）→恢复面（reclaiming/
        收据 sent 在——重核四件，不重发信号）→已退收口（verifier 全量：
        docker 四元组核+共享目标卡资源判定+identity 三面/row.port 同代，
        defer 解除）→在跑维持 managed_deferred；记录在+无行+无 entry→
        §5 三桶（收据同代核——跨代收据不分类 completed/recovering）。"""
        inst_path = str(self.root / "data" / "engine-instances"
                        / f"{engine_id}.json")
        try:
            rec = launch_txn.load_instance_record(inst_path)
        except launch_txn.InstanceRecordUnusable:
            return [f"managed_deferred: {engine_id} "
                    "(instance_record_unusable——阻断不猜)"]
        if rec is None:
            return [f"managed_deferred: {engine_id} "
                    "(instance_record_missing——阻断不猜)"]
        try:
            file_receipt = self._read_reclaim_receipt(engine_id)
        except _ReceiptUnusable as exc:
            # 8207054716⑥：损坏/不可读收据≠missing——证据不足 defer 保留
            # 现场，不得当无收据误归 orphan 误导人工处置
            return [f"managed_deferred: {engine_id} "
                    f"(receipt_unusable——{exc})"]
        key = (entry or {}).get("device_key")
        row = host_leases.lookup(self.lease_state_dir, key) \
            if key else None
        if row is None:
            # 无 entry key：恢复定位链=**实例记录 resource_key**（reserve
            # 起必持久——post-spawn 无 entry 无收据同面恢复，不归 orphan）
            # →文件收据 resource_key
            rk = rec.get("resource_key")
            if not (isinstance(rk, str) and rk):
                rk = (file_receipt or {}).get("resource_key")
            row = host_leases.lookup(self.lease_state_dir, rk) \
                if isinstance(rk, str) and rk else None
            if row is not None:
                key = rk
        # 收据同代核（跨代收据不参与分类）：行在=行内持久收据权威；
        # 行已删=文件副本（resource_key 定位恢复+终态分类同源）
        receipt = (row or {}).get("reclaim_receipt") or {}
        if not receipt and row is None and isinstance(file_receipt, dict):
            if (file_receipt.get("instance_id") == rec.get("instance_id")
                    and file_receipt.get("generation")
                    == rec.get("generation")):
                receipt = file_receipt
        if (receipt and (receipt.get("instance_id")
                         != rec.get("instance_id")
                         or receipt.get("generation")
                         != rec.get("generation"))):
            receipt = {}
        attempt = receipt.get("attempt")
        if row is None:
            # §5 三桶：记录在+无 lease 行+无 entry（收据同代核后分类）；
            # ⑤轮：实例记录完成标记（必持久）优先——文件收据缺失不误标
            marker = rec.get("reclaim_completed")
            if (isinstance(marker, dict)
                    and marker.get("instance_id") == rec.get("instance_id")
                    and marker.get("generation") == rec.get("generation")):
                return [f"completed_record: {engine_id} "
                        "(实例记录完成标记在——合法终态非孤儿)"]
            if attempt == "confirmed_exit":
                return [f"completed_record: {engine_id} "
                        "(同代完成收据在——合法终态非孤儿)"]
            if attempt == "sent":
                return [f"recovering_record: {engine_id} "
                        "(结果不明收据在——恢复面待核，不触碰)"]
            return [f"orphan_record: {engine_id} "
                    "(未核实且无完成/恢复收据——显式孤儿面，人工裁决)"]
        if row.get("state") not in ("lease", "pending_verify"):
            return [f"managed_deferred: {engine_id} "
                    f"(row_state={row.get('state')!r}——阻断不猜)"]
        # 8207054716 小项：定位后**尽早**核 row identity（记录 vs 行同代
        # 同身份）——异身份先 defer，不对错误对象做现场探针
        if (row.get("instance_id") != rec.get("instance_id")
                or row.get("generation") != rec.get("generation")):
            return [f"managed_deferred: {engine_id} "
                    "(row 身份与实例记录不符——defer 阻断不猜零探针)"]
        # 进程面 row.port 与 spec/记录端口同代比较（整体层③）
        if row.get("port") != spec.get("port"):
            return [f"managed_deferred: {engine_id} "
                    "(row.port 与声明端口不一致——阻断不猜)"]
        # 恢复面/收口共享：退场现核（8209308884②：与 stop 共用同一按完整
        # CID 的退出/同代身份判据——形状严格+四元组核，畸形/不符=defer
        # 保留租约；缺 persisted expected identity=defer）
        if spec.get("type") == "docker":
            expect_cid = (entry or {}).get("container_id") \
                or rec.get("container_id")
            if not (isinstance(expect_cid, str) and expect_cid):
                return [f"managed_deferred: {engine_id} "
                        "(缺 persisted expected identity（container_id）"
                        "——defer 阻断不猜)"]
            decl = (entry or {}).get("device_declared") or {}
            device_value = decl.get("uuid") \
                or device_contract.selector_value(key)
            try:
                verdict = self._docker_exit_verdict(
                    expect_cid, rec, spec, device_value,
                    allow_missing=(attempt == "confirmed_exit"))
            except ProbeError as exc:
                return [f"managed_deferred: {engine_id} "
                        f"(退场证据不可读 {exc}——defer 阻断不猜)"]
            except ValueError as exc:
                return [f"managed_deferred: {engine_id} "
                        f"(退场证据/身份不符 {exc}——defer 阻断不猜)"]
            exited = verdict == "exited"
        else:
            holder = row.get("holder") if isinstance(row.get("holder"),
                                                     dict) else {}
            hv = device_contract.holder_verdict(
                holder.get("pid") or (entry or {}).get("pid"),
                holder.get("start_time"),
                stat_reader=self._stat_reader)
            exited = hv == "exited"
        if not exited:
            if attempt == "sent":
                return [f"recovering: {engine_id} "
                        "(信号已发退场未证——保留阻断恢复重核，不重发)"]
            return [f"managed_deferred: {engine_id} "
                    "(pending_reclaim——对象在跑，声明/账本/租约保留)"]
        # 资源核（Darwin 统一内存走 footprint+pgid+port；Linux GPU 走共享目标卡判定）
        try:
            po = port_owner(spec["port"])
        except Exception:  # noqa: BLE001 — 探测异常=未知
            po = "probe-failed"
        if key == device_contract.UNIFIED_MEMORY_DOMAIN:
            h_pid = (row.get("holder") or {}).get("pid") \
                or (entry or {}).get("pid")
            rel = device_contract.darwin_process_release_verdict(
                h_pid, runner=self.device_runner)
            if rel.get("released") is None:
                return [f"recovering: {engine_id} "
                        "(Darwin 统一内存释放不可判定——保留阻断恢复重核)"]
            avail = device_contract.resource_available_verdict([
                {"source": "darwin_footprint",
                 "free": rel.get("footprint_clear")},
                {"source": "darwin_pgid", "free": rel.get("pgid_clear")},
                {"source": "port_check", "free": po is None}])
        else:
            try:
                occ = self._probe_occupancy(spec=spec)
                occ_rows = occ if isinstance(occ, list) else None
            except Exception:  # noqa: BLE001 — 采集异常=观测失败
                occ_rows = None
            occ_free = self._target_card_free(occ_rows, key)
            if occ_free is None:
                return [f"recovering: {engine_id} "
                        "(目标卡资源不可判定——保留阻断恢复重核)"]
            avail = device_contract.resource_available_verdict([
                {"source": "compute_apps", "free": occ_free},
                {"source": "port_check", "free": po is None}])
        if avail != "available":
            return [f"recovering: {engine_id} "
                    f"(资源未释放/不可观测 {avail}——保留阻断恢复重核)"]
        # identity 三面现核（entry/记录/行同代；entry 摘除恢复面跳过）
        if entry is not None and entry                 and (entry.get("generation") != rec.get("generation")
                     or entry.get("instance_id") != rec.get("instance_id")
                     or entry.get("spec_fp")
                     != rec.get("config_fingerprint")):
            return [f"managed_deferred: {engine_id} "
                    "(现场身份三面不一致——阻断不猜零删行)"]
        # ⑥Mac 票⑤：身份先验于 CAS/收据——entryless 面声明指纹/形态漂移
        # 在置位前拒绝（原账逐字节不变零信号）；同声明正例续行
        dev_res = device_contract.spec_device_key(
            spec, runner=self.device_runner, platform=self._platform)
        rec_fp_now = launch_txn.canonical_fingerprint(
            {**spec, "device": dev_res["normalized"]}) \
            if dev_res.get("normalized") else None
        if (not rec_fp_now
                or rec_fp_now != rec.get("config_fingerprint")):
            return [f"managed_deferred: {engine_id} "
                    "(声明规范化指纹与记录不符——零写零信号)"]
        if rec.get("container_id") and spec.get("type") != "docker":
            return [f"managed_deferred: {engine_id} "
                    "(持久形 docker 而声明非 docker——形态漂移零写)"]
        # mark（无标记则补——已退收口面；恢复面已有标记幂等）；8209308884①：
        # 本事务持有的 mark 在领取/标记时捕获，完成段 release 全等核用
        try:
            mr = host_leases.mark_reclaiming(
                self.lease_state_dir, resource_key=key, root=str(self.root),
                instance_id=rec["instance_id"],
                generation=rec["generation"], actor="reconcile",
                clock=self._clock)
        except host_leases.LeaseConflict as exc:
            return [f"managed_deferred: {engine_id} "
                    f"(reclaim CAS 冲突 {exc}——零写)"]
        mark_held = dict(row.get("reclaiming") or {})
        if isinstance(mr, dict) and isinstance(mr.get("mark"), dict):
            mark_held = dict(mr["mark"])
        # 8207054716③+8209308884①：confirmed 只能由统一 verifier 完成段在
        # sent 基础上产生——无信号完成面（对象自退，从未走过 stop 信号段）
        # 先领取+durable sent（空信号段：退场已证=无需信号），再 confirmed；
        # **confirmed 行恢复=纯收口不重领信号**（claim_and_persist 拒
        # confirmed 回退；sent 行恢复同不重领——只重核退场）
        if attempt == "sent" or attempt == "confirmed_exit":
            pass                          # 收据已在（原 owner 链保持）
        else:
            owner_token = (f"reconcile:{os.getpid()}:"
                           f"{uuid.uuid4().hex[:8]}")
            cl = host_leases.claim_and_persist(
                self.lease_state_dir, resource_key=key,
                owner=owner_token, root=str(self.root),
                instance_id=rec["instance_id"],
                generation=rec["generation"],
                receipt={"instance_id": rec["instance_id"],
                         "generation": rec["generation"],
                         "action": "reconcile", "attempt": "sent",
                         "actor": "reconcile", "resource_key": key,
                         "ts": self._clock()},
                clock=self._clock)
            if not cl.get("claimed"):
                # 3.11 兼容（PEP 701 前跨行 f-string 表达式非法）：局部变量
                claim_who = cl.get("owner") or cl.get("reason")
                return [f"managed_deferred: {engine_id} "
                        f"(信号领取未得（{claim_who}）——零写零收口)"]
            receipt = cl["receipt"]
            if isinstance(cl.get("mark"), dict):
                mark_held = dict(cl["mark"])
        if self._finish_reclaim_transaction(engine_id, key, rec, row,
                                            actor="reconcile",
                                            receipt={**receipt,
                                                     "instance_id":
                                                     rec["instance_id"],
                                                     "generation":
                                                     rec["generation"],
                                                     "action": "reconcile",
                                                     "actor": "reconcile",
                                                     "resource_key": key},
                                            mark_held=mark_held,
                                            spec=spec, entry=entry,
                                            attempt=attempt):
            return [f"reclaimed: {engine_id} "
                    "(verifier 收口——租约解除/账面摘除/实例记录保留)"]
        return [f"recovering: {engine_id} "
                "(租约解除未完成——收据在恢复面完成账面)"]

    def managed_reclaim(self, engine_id: str, spec: dict, *,
                        actor: str, action: str = "stop") -> dict:
        """R4c-b 统一受管回收公共入口（整体层 8205700450⑥：orphan
        uninstall/converge 等面接同一事务与恢复面）。非受管={"handled":
        False}（调用方旧路径）；受管=§3.1 事务全序（结果 stopped/
        already_stopped 或 pending_reclaim 409）。action（8207054716⑤B）
        入收据审计面：stop（保声明）与 uninstall（调用方摘声明）明确
        区分。"""
        with self.lock:
            entry = self.store.read()["engines"].get(engine_id)
            if not self.is_managed_object(engine_id, entry):
                return {"handled": False}
            return {"handled": True,
                    **self._managed_reclaim_stop(engine_id, spec, entry,
                                                 actor=actor,
                                                 action=action)}

    def is_managed_object(self, engine_id: str, entry=_ENTRY_UNSET) -> bool:
        """受管对象统一判定（R4b 票③）：entry.device_key ∨ 实例记录文件在
        ——adopt 写点③无 device_key 亦被覆盖；**记录不可读=受管阻断非忽略**
        （fail-closed）；记录与 entry 身份不符同样阻断（不自动接管）。
        安全扫描 F3 并入：entry 省参（哨兵）时**自读账本**——adopt/sleep/
        卸载收敛等调用面不因省参绕过 device_key 面。entry=None=调用方已
        判定查无 entry（**不重读**，F4 点核轮二：避免重读掩盖「已判定无
        运行账」语义）。过渡判据：R4c 以租约在册+verifier 取代。"""
        if entry is _ENTRY_UNSET:
            entry = self.store.read()["engines"].get(engine_id)
        if entry and entry.get("device_key"):
            return True
        path = self.root / "data" / "engine-instances" / f"{engine_id}.json"
        if not path.exists():
            return False
        try:
            rec = launch_txn.load_instance_record(str(path))
        except launch_txn.InstanceRecordUnusable:
            return True                   # 不可读=阻断（非忽略）
        if entry and rec:
            if (rec.get("instance_id") != entry.get("instance_id")
                    or rec.get("generation") != entry.get("generation")):
                return True               # 记录与账本身份不符=阻断
        return True

    def _staged_instance_record(self, engine_id: str, spec: dict,
                                dev: dict) -> tuple[dict, str]:
        """受管形实例身份（R4b；票② 8186073205 分阶段：**仅内存分配**，
        不落盘——instance_id 稳定、运行代每发射递增、规范化 selector 入实例
        指纹。落盘在 reserve 成功后、launcher 前由调用方原子执行（写失败=
        可证 pre-spawn 撤销；reserve 冲突/撤销不留记录，杜绝「无对象但
        is_managed 恒阻断」死锁；spawn 后任何失败绝不删记录）。"""
        inst_path = str(self.root / "data" / "engine-instances"
                        / f"{engine_id}.json")
        norm_spec = {**spec, "device": dev["normalized"]}
        fp = launch_txn.canonical_fingerprint(norm_spec)
        rec = launch_txn.load_instance_record(inst_path)
        rec = launch_txn.bump_generation(rec, fingerprint=fp,
                                         resource_key=dev["key"],
                                         clock=self._clock) if rec \
            else launch_txn.new_instance_record(fp, resource_key=dev["key"],
                                                clock=self._clock)
        return rec, inst_path

    @staticmethod
    def _persist_instance_record(inst_path: str, rec: dict) -> None:
        """票②：reserve 成功后、launcher 前的原子持久化点——OSError 转可
        证 pre-spawn 断链（LaunchNotStarted，撤销本次预留，无 entry 无对象
        不写半记录）。"""
        try:
            launch_txn.save_instance_record(inst_path, rec)
        except OSError as exc:
            raise launch_txn.LaunchNotStarted(
                f"实例身份持久化失败（未创建运行对象）：{exc}") from exc

    def _darwin_host_profile(self) -> dict:
        """Darwin 统一内存只读画像（可经 device_runner 注入测试）。"""
        return device_mod.host_profile(
            platform="darwin", machine="arm64",
            runner=self.device_runner or subprocess.run)

    @staticmethod
    def _verify_declared_assets(spec: dict) -> dict:
        """P2 K05/M01/L01：发射前核验 spec.assets 中的本机资产（常规文件、拒 symlink、SHA256）。"""
        assets = spec.get("assets")
        if not isinstance(assets, dict) or not assets:
            return {}
        verified: dict = {}
        for role in sorted(assets):
            item = assets[role]
            if not isinstance(item, dict):
                raise StartFailed(f"资产声明 {role} 非对象——拒发射")
            path = item.get("path")
            expected = item.get("sha256")
            res = readiness.verify_asset_sha256(path, expected, reject_symlink=True)
            if not res.get("ok"):
                raise StartFailed(
                    f"资产 {role} 核验失败（{res.get('reason')}）——拒发射")
            verified[role] = res
        return verified

    def _start_managed_darwin(self, engine_id: str, spec: dict,
                              dev: dict) -> dict:
        """P2 Mac Darwin 统一内存受管发射链（R4c-c / M01 / M02 / M03）。

        全序：资产非符号链接+SHA256 核验 → M02 发射预算闸（预检+锁内重核防 TOCTOU）
        → 共享宿主锁 reserve（单一重负载域 darwin-unified-memory）→ 记录本代日志偏移 →
        Popen(start_new_session=True) → holder(pid+lstart) 双核 → _wait_ready →
        Metal 层卸载日志证明（llama_cpp_metal 必过，拒 CPU-only 0/N）→
        /v1/models served_name 匹配证明 → 锁内 _commit_gate → commit 租约 → 两阶段发布。"""
        if spec.get("type") == "docker":
            raise StartFailed("Darwin 统一内存域仅支持原生进程形态，不支持 docker")
        key = dev["key"]
        peak_bytes = (dev.get("normalized") or {}).get("peak_memory_bytes")
        self._verify_declared_assets(spec)
        budget_pre = device_contract.darwin_budget_verdict(
            self._darwin_host_profile(), peak_bytes)
        if not budget_pre.get("allowed"):
            raise StartFailed(
                f"Darwin 统一内存预算不足或不可观测（{budget_pre.get('reason')}）——拒发射")
        rec, inst_path = self._staged_instance_record(engine_id, spec, dev)
        adapter = spec.get("managed_adapter")
        require_model_match = (
            adapter == "llama_cpp_metal"
            or spec.get("verify_served_model") is True
        )
        ctx: dict = {}

        def budget_validator():
            bv = device_contract.darwin_budget_verdict(
                self._darwin_host_profile(), peak_bytes)
            if not bv.get("allowed"):
                raise host_leases.LeaseConflict(
                    f"Darwin 统一内存预算不足或不可观测（{bv.get('reason')}）——锁内复核拒发射")

        def launcher(_ctx):
            try:
                self._persist_instance_record(inst_path, rec)
                argv = resolve_launch_argv(spec["launch"]["argv"],
                                           spec.get("params"))
                user_env = dict((spec.get("launch") or {}).get("env") or {})
                env = {**os.environ, **user_env}
            except launch_txn.LaunchNotStarted:
                raise
            except Exception as exc:  # noqa: BLE001
                raise launch_txn.LaunchNotStarted(
                    f"pre-spawn 失败（未创建运行对象）：{exc!r}") from exc
            try:
                log_dir = self.root / "logs" / "engines"
                log_dir.mkdir(parents=True, exist_ok=True)
                log_file = log_dir / f"{engine_id}.log"
                start_offset = log_file.stat().st_size if log_file.exists() else 0
                logf = open(log_file, "ab")
            except OSError as exc:
                raise launch_txn.LaunchNotStarted(
                    f"日志面准备失败（未创建运行对象）：{exc}") from exc
            with logf:
                try:
                    proc = subprocess.Popen(argv, env=env, stdout=logf,
                                            stderr=subprocess.STDOUT,
                                            start_new_session=True)
                except Exception as exc:  # noqa: BLE001
                    raise launch_txn.LaunchNotStarted(
                        f"Popen 同步失败（未创建运行对象）：{exc}") from exc
            holder = {"pid": proc.pid,
                      "start_time": self._stat_reader(proc.pid)}
            if not host_leases._valid_holder(holder):
                raise LaunchEvidenceUnknown(
                    "holder start_time 不可读——身份不足，阻断留证")
            _ctx["holder"] = holder
            _ctx["resource_key"] = key
            _ctx["peak_memory_bytes"] = peak_bytes
            deadline = self._monotonic() + float(spec.get("ready_timeout", 60))
            self._wait_ready(engine_id, spec, proc, deadline=deadline,
                             error_factory=LaunchEvidenceUnknown)
            if adapter == "llama_cpp_metal":
                metal_ev = readiness.probe_metal_log_evidence(
                    log_file, start_offset=start_offset)
                if not metal_ev.get("verified"):
                    raise LaunchEvidenceUnknown(
                        f"Metal 硬件加速未证实（{metal_ev.get('reason')}）——"
                        "仅 CPU 不得标为 Metal 就绪，保留待回收")
                ctx["metal_evidence"] = metal_ev
            if require_model_match and (spec.get("models") or []):
                rem = max(0.5, min(3.0, deadline - self._monotonic()))
                mp = readiness.probe_served_models(spec["port"], timeout_s=rem)
                mev = readiness.evaluate_model_evidence(
                    spec.get("models"), mp,
                    instance_id=rec["instance_id"],
                    generation=rec["generation"],
                    task=spec.get("task") or "llm")
                if mev["state"] != "matched":
                    raise LaunchEvidenceUnknown(
                        f"目标模型未就绪（state={mev['state']}, "
                        f"served={mev.get('served_models')}）——阻断留证")
                ctx["model_evidence"] = mev
            winner = port_owner(spec["port"])
            if winner != proc.pid:
                raise LaunchEvidenceUnknown(
                    f"端口 {spec['port']} 同代终检失败（PID {winner} 抢先）"
                    "——阻断留证")
            holder_now = {"pid": proc.pid,
                          "start_time": self._stat_reader(proc.pid)}
            if holder_now != holder:
                raise LaunchEvidenceUnknown(
                    "同代终检失败：holder 双核变更——阻断留证")
            if self._monotonic() >= deadline:
                raise LaunchEvidenceUnknown(
                    "证据/就绪窗尽——迟到 commit 不晋升（恰到期拒）")
            ctx["proc"] = proc
            ctx["holder"] = holder
            ctx["deadline"] = deadline
            _ctx["deadline"] = deadline
            _ctx["proc"] = proc
            return holder

        try:
            launch_txn.launch(self.lease_state_dir, root=str(self.root),
                              resource_key=key,
                              instance_id=rec["instance_id"],
                              port=spec["port"],
                              generation=rec["generation"],
                              launcher=launcher, clock=self._clock,
                              validator=budget_validator,
                              commit_validator_factory=lambda c: (
                                  lambda: self._monotonic()
                                  < c.get("deadline")
                                  and self._commit_gate(c)))
        except launch_txn.LaunchNotStarted as e:
            raise StartFailed(str(e)) from e
        except launch_txn.CommitConflict as e:
            raise EngineOpError(
                f"{e}——提交冲突：运行对象已创建，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e
        except host_leases.LeaseConflict as e:
            raise StartFailed(str(e)) from e
        except LaunchEvidenceUnknown as e:
            raise EngineOpError(
                f"{e}——已创建对象证据不足：保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e

        proc = ctx["proc"]
        entry = {"pid": proc.pid, "port": spec["port"], "started_at": _now(),
                 "spec_fp": rec["config_fingerprint"],
                 "device_key": key, "device_declared": spec.get("device"),
                 "device_normalized": dev["normalized"],
                 "instance_id": rec["instance_id"],
                 "generation": rec["generation"]}
        if "model_evidence" in ctx:
            entry["model_evidence"] = ctx["model_evidence"]
        if "metal_evidence" in ctx:
            entry["metal_evidence"] = ctx["metal_evidence"]
        try:
            health = self.probe_health(spec)
        except Exception as exc:  # noqa: BLE001
            raise EngineOpError(
                f"lease 已提交但健康探测失败（{exc!r}）——entry 不发布、"
                "不宣称健康，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": "unknown", "pending_reclaim": True}
        try:
            self.store.set_engine(engine_id, entry)
        except Exception as exc:  # noqa: BLE001
            raise EngineOpError(
                f"lease 已提交但 entry 发布失败（{exc!r}）——不可路由，"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        try:
            self.note_health(engine_id, health, spec=spec)
        except Exception as exc:  # noqa: BLE001
            raise EngineOpError(
                f"lease 已提交但 health 记账失败（{exc!r}）——entry 保持候选形，"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": health}
        entry.pop("pending_reclaim", None)
        try:
            self.store.set_engine(engine_id, entry)
        except Exception as exc:  # noqa: BLE001
            with self._inflight_lock:
                self._health_cache.pop(engine_id, None)
            raise EngineOpError(
                f"lease 已提交但可路由翻转失败（{exc!r}）——entry 保持候选形，"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        out = {"status": "started", "pid": proc.pid, "port": spec["port"],
               "health": health, "device_key": key}
        if "model_evidence" in ctx:
            out["model_evidence"] = ctx["model_evidence"]
        if "metal_evidence" in ctx:
            out["metal_evidence"] = ctx["metal_evidence"]
        return out

    def _start_managed(self, engine_id: str, spec: dict, dev: dict) -> dict:
        """受管发射链（R4b）：占用闸（reserve 前只读采集，外部占用/不可观测
        不抢占）→ 锁内 reserve（validator 持锁重采样闭合 TOCTOU；实例/端口/
        运行代/资源键）→ launcher 发射（断链前置拒绝；现场证据核：pid→uuid≡
        声明 + 外部占用 clear；holder=PID+start_time 双核）→ 重取锁 commit
        运行租约。就绪失败=不 kill/不清账/不删租约——对象/声明/账本/租约
        全保留（pending_reclaim，R4c 完整 verifier 处置；Mac 冻结不留可调用
        删除面）。Docker 形见 _start_docker_managed。"""
        key = dev["key"]
        if spec.get("type") == "docker":
            return self._start_docker_managed(engine_id, spec, dev)
        value = device_contract.selector_value(key)
        user_env = dict((spec.get("launch") or {}).get("env") or {})
        if "CUDA_VISIBLE_DEVICES" in user_env \
                and not device_contract._same_uuid(
                    user_env["CUDA_VISIBLE_DEVICES"], value):
            # 8189978360②：冲突判定与 binding_verdict 同源（casefold）——
            # 用户 env 大写同卡=同义不冲突（canonical 载体覆盖）；异卡仍拒
            # 绑定冲突：拒绝静默覆盖（用户显式 env 与声明设备不一致）——
            # 配置级拒绝，先于占用探针
            raise StartFailed(
                "绑定冲突：launch.env CUDA_VISIBLE_DEVICES 与声明设备不一致"
                "——拒绝静默覆盖")
        self._occupancy_gate_pre_reserve(value)
        rec, inst_path = self._staged_instance_record(engine_id, spec, dev)
        ctx: dict = {}

        def occupancy_validator():
            """锁内证据核验（F4 钉：采样→reserve 同一决定锁事务；持锁后
            必须重采样闭合 TOCTOU）：只做有界只读核验，不 spawn/不等待；
            未知/外部占用 → LeaseConflict 零写（launcher 零调用）。"""
            occ = self._probe_occupancy()
            if occ is None:
                raise host_leases.LeaseConflict(
                    "宿主占用不可观测——不抢占（锁内复核）")
            target_pids = [row["pid"] for row in occ
                           if device_contract._same_uuid(row.get("uuid"), value)]   # 目标卡口径
            verdict = device_contract.external_occupancy_verdict(
                {"compute_pids": target_pids, "managed_pids": []})
            if verdict != "clear":
                raise host_leases.LeaseConflict(
                    f"目标设备存在未收编占用（{verdict}）——不抢占"
                    "（锁内复核）")

        def launcher(_ctx):
            # 票②：reserve 成功后、launcher 前原子持久化——写失败=可证
            # pre-spawn 撤销（无 entry 无对象不写半记录）
            # 追加票①（8195600399①）：pre-spawn 确定未创建段（persist/
            # argv/env/断链/日志面）任何异常——含非 OSError（参数形状
            # 畸形等）——统一 LaunchNotStarted 撤销（不泛化 post-spawn）
            try:
                self._persist_instance_record(inst_path, rec)
                argv = resolve_launch_argv(spec["launch"]["argv"],
                                           spec.get("params"))
                env = {**os.environ, **user_env,
                       "CUDA_VISIBLE_DEVICES": value}
                # 断链前置（构造终形后核验；不通过=未创建运行对象——可证
                # pre-spawn，唯一可撤销面）
                if not device_contract.binding_in_launch(None, env, key):
                    raise launch_txn.LaunchNotStarted(
                        "发射绑定断链（CUDA_VISIBLE_DEVICES 非声明裸值）")
            except launch_txn.LaunchNotStarted:
                raise
            except Exception as exc:  # noqa: BLE001 — pre-spawn=可证未创建
                raise launch_txn.LaunchNotStarted(
                    f"pre-spawn 失败（未创建运行对象）：{exc!r}") from exc
            try:
                log_dir = self.root / "logs" / "engines"
                log_dir.mkdir(parents=True, exist_ok=True)
                log_file = log_dir / f"{engine_id}.log"
                logf = open(log_file, "ab")
            except OSError as exc:
                # 补充票③：Popen 前日志面准备失败=确定未创建（可证
                # pre-spawn）——撤销预留，不占 pending 阻断资源
                raise launch_txn.LaunchNotStarted(
                    f"日志面准备失败（未创建运行对象）：{exc}") from exc
            with logf:
                try:
                    proc = subprocess.Popen(argv, env=env, stdout=logf,
                                            stderr=subprocess.STDOUT,
                                            start_new_session=True)
                except Exception as exc:  # noqa: BLE001 — Popen 抛错即
                    # 未创建（⑦同步失败面；含非 OSError 派生）
                    raise launch_txn.LaunchNotStarted(
                        f"Popen 同步失败（未创建运行对象）：{exc}") from exc
            holder = {"pid": proc.pid,
                      "start_time": self._stat_reader(proc.pid)}
            if not host_leases._valid_holder(holder):
                raise LaunchEvidenceUnknown(
                    "holder start_time 不可读——身份不足，阻断留证")
            # 追加票②（8195600399②）：holder 算出即存事务 ctx——此后任何
            # post-spawn 失败转待核验时随行持久化（凭账可核）
            _ctx["holder"] = holder
            _ctx["device_value"] = value
            # §3.2（8191181818）：同一单调 deadline 贯穿现场/就绪——不在
            # ready 重置；现场窗封顶于剩余预算
            deadline = self._monotonic() + float(spec.get("ready_timeout", 60))
            # 现场证据核（构造 env≠现场证据）：pid→uuid≡声明 + 外部占用
            self._onsite_evidence_check(proc.pid, value, deadline=deadline,
                                        exit_check=lambda: proc.poll()
                                        is not None)
            # ready 门（锁外等待；窗内提前退出立即留证）
            self._wait_ready(engine_id, spec, proc, deadline=deadline,
                             error_factory=LaunchEvidenceUnknown)
            # 同代终检（B 接管屏障）：就绪后端口仍归本进程
            winner = port_owner(spec["port"])
            if winner != proc.pid:
                raise LaunchEvidenceUnknown(
                    f"端口 {spec['port']} 同代终检失败（PID {winner} 抢先）"
                    "——阻断留证")
            # 终检重采样（整体层 8194631122①/Mac 8194160325②）：提交前
            # ready 窗内证据刷新——holder 双核一致+现场占用重采样（外部
            # 同卡变更/观测丢失拒）；提交后长期监测归 R4c-a
            holder_now = {"pid": proc.pid,
                          "start_time": self._stat_reader(proc.pid)}
            if holder_now != holder:
                raise LaunchEvidenceUnknown(
                    "同代终检失败：holder 双核变更——阻断留证")
            self._onsite_evidence_check(proc.pid, value, deadline=deadline,
                                        exit_check=lambda: proc.poll()
                                        is not None)
            # 迟到 commit 不晋升（恰到期 >= 拒）——TTL 面由 commit 定形
            if self._monotonic() >= deadline:
                raise LaunchEvidenceUnknown(
                    "证据/就绪窗尽——迟到 commit 不晋升（恰到期拒）")
            ctx["proc"] = proc
            ctx["holder"] = holder
            ctx["deadline"] = deadline       # 尾段闭包通道
            _ctx["deadline"] = deadline      # 事务 ctx（锁内 validator 用）
            _ctx["proc"] = proc              # 补充票②A：gate 单样本重核读
            return holder

        try:
            launch_txn.launch(self.lease_state_dir, root=str(self.root),
                              resource_key=key,
                              instance_id=rec["instance_id"],
                              port=spec["port"],
                              generation=rec["generation"],
                              launcher=launcher, clock=self._clock,
                              validator=occupancy_validator,
                              commit_validator_factory=lambda c: (
                                  lambda: self._monotonic()
                                  < c.get("deadline")
                                  and self._commit_gate(c)))
        except launch_txn.LaunchNotStarted:
            raise StartFailed(
                "发射绑定断链——未创建运行对象（本次预留已撤销）") from None
        except launch_txn.CommitConflict as e:
            # 补充票①：post-spawn 提交面冲突=运行对象已在跑——pending_reclaim
            # 409（保留对象+预留/待核验行），不笼统 StartFailed
            raise EngineOpError(
                f"{e}——提交冲突：运行对象已创建，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e
        except host_leases.LeaseConflict as e:
            # 锁内 validator/预留面冲突：零写零信号语义（launcher 未调用），
            # 转 StartFailed 保 HTTP 面
            raise StartFailed(str(e)) from e
        except LaunchEvidenceUnknown as e:
            # 8188515400③：post-spawn 证据失败（holder/现场）统一
            # pending_reclaim 409——保留对象与账面，原始异常链；reserve 面
            # 不经此（LaunchNotStarted/CommitConflict/LeaseConflict 已分流）
            raise EngineOpError(
                f"{e}——已创建对象证据不足：保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e
        proc = ctx["proc"]
        holder = ctx["holder"]
        # §3.2 一次性 commit：至此 lease 已提交（ready/同代终检在 commit
        # 前完成）——entry/health 此刻才发布可路由面（对象未就绪不写
        # lease 或可路由）
        entry = {"pid": proc.pid, "port": spec["port"], "started_at": _now(),
                 "spec_fp": rec["config_fingerprint"],   # normalized 有效配置
                 "device_key": key, "device_declared": spec.get("device"),
                 "device_normalized": dev["normalized"],
                 "instance_id": rec["instance_id"],
                 "generation": rec["generation"]}
        # §3.2 实现票③（8194029034）：发布面失败分类——lease 已提交但
        # entry 未发布=不可路由，pending_reclaim 409 明示恢复归 R4c；
        # entry 写失败不清 lease/不杀对象
        # §3.2 实现票③+④+安全扫描①（8194029034/8194160325）：两阶段
        # 发布——先写不可路由候选形（health=unknown+pending_reclaim），
        # note 成功后原子翻转可路由形；note/翻转任一失败=保留候选形
        #（零补偿依赖，无 healthy 残留恒成立）；探测失败=entry 不发布
        try:
            health = self.probe_health(spec)
        except Exception as exc:  # noqa: BLE001 — 发布失败不掩盖
            raise EngineOpError(
                f"lease 已提交但健康探测失败（{exc!r}）——entry 不发布、"
                "不宣称健康，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": "unknown", "pending_reclaim": True}
        try:
            self.store.set_engine(engine_id, entry)      # 阶段一：候选形
        except Exception as exc:  # noqa: BLE001 — 发布失败不掩盖
            raise EngineOpError(
                f"lease 已提交但 entry 发布失败（{exc!r}）——不可路由，"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        try:
            self.note_health(engine_id, health, spec=spec)
        except Exception as exc:  # noqa: BLE001 — 候选形保留（无残留）
            raise EngineOpError(
                f"lease 已提交但 health 记账失败（{exc!r}）——entry 保持"
                "候选形（health=unknown/pending_reclaim，无 healthy 残留），"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": health}
        entry.pop("pending_reclaim", None)
        try:
            self.store.set_engine(engine_id, entry)      # 阶段二：翻转
        except Exception as exc:  # noqa: BLE001 — 翻转失败保持候选形
            # F4 钉③：不留 healthy 缓存+unknown entry 不一致——清快照
            #（尽力；权威面=entry gate，monitor 节拍重采被 gate 兜底）
            with self._inflight_lock:
                self._health_cache.pop(engine_id, None)
            raise EngineOpError(
                f"lease 已提交但可路由翻转失败（{exc!r}）——entry 保持"
                "候选形（无 healthy 残留），保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        return {"status": "started", "pid": proc.pid, "port": spec["port"],
                "health": health, "device_key": key}

    def _start_docker_managed(self, engine_id: str, spec: dict,
                              dev: dict) -> dict:
        """受管容器发射链（R4b）：占用闸（reserve 前，外部占用/不可观测不
        抢占）→ `--gpus device=<裸值>` 替换 gpu_role `--gpus all`（声明选入
        覆盖）+受管标签 → 断链前置（构造终形）→ launch_txn 事务：docker run
        → **inspect 全字段核**（完整 64-hex Id≡run stdout、State.Running/
        State.Pid、Config.Labels container_verdict、HostConfig.DeviceRequests
        与目标 UUID 唯一对应——af.device 标签仅辅助不替代、HostPort≡声明
        端口、holder 双核、现场占用 clear）→ commit。DockerUnavailable/
        非零 rc/inspect/compute 异常≠未创建——一律按已创建失败阻断留证
        （pending_verify，容器保留不杀未核对象）；仅断链前置这类可证
        pre-spawn 才撤销预留。就绪失败=不 rm/不清账/不删租约——容器/声明/
        账本/租约全保留（pending_reclaim，R4c 完整 verifier 处置）。卷校验与
        legacy 同序同函数。"""
        self._docker_alive()  # B5-15：CLI/daemon 缺失 fail-visible（pre-spawn 可证）
        key = dev["key"]
        value = device_contract.selector_value(key)
        adapter = spec.get("managed_adapter")
        is_atlasinfer = adapter == "atlasinfer"
        verified_assets = self._verify_declared_assets(spec)
        self._occupancy_gate_pre_reserve(value, spec=spec)
        rec, inst_path = self._staged_instance_record(engine_id, spec, dev)
        port = spec["port"]
        name = _container_name(engine_id)
        for vol in spec.get("volumes") or []:
            for field in ("host", "container"):
                v = vol.get(field)
                if not isinstance(v, str) or not v or not os.path.isabs(v):
                    raise StartFailed(
                        f"bind-mount {field} 必须是非空绝对路径（{v!r}）")
                fi = mount_field_issue(v)
                if fi:
                    raise StartFailed(f"bind-mount {field} {fi}")
            issues = bind_mount_launch_issues(vol["host"])
            if issues:
                raise StartFailed(
                    f"bind-mount 安全检查未通过（{vol['host']}）："
                    f"{'；'.join(issues)}")
        cport = _container_port_of(spec)
        if is_atlasinfer:
            # 0.1.72 P2：AtlasInfer 加固容器——双口仅绑定 127.0.0.1、非 root、只读根、
            # cap-drop=ALL、0600 serve.conf 挂载传递随机 admin-token（零 -e / 零 CLI 明文）
            admin_port = spec.get("admin_port")
            admin_cport = spec.get("admin_container_port", 8081)
            if isinstance(admin_port, bool) or not isinstance(admin_port, int) \
                    or not (1 <= admin_port <= 65535):
                raise StartFailed("AtlasInfer 受管容器必须声明合法回环 admin_port")
            user_env = spec.get("env") or {}
            if "ATLASINFER_ADMIN_TOKEN" in user_env:
                raise StartFailed(
                    "禁止经 -e ATLASINFER_ADMIN_TOKEN 明文传递管理令牌（须经 0600 配置文件）")
            model_info = verified_assets.get("model")
            if not model_info:
                raise StartFailed("AtlasInfer 受管容器必须声明并核验 assets.model")
            model_real = model_info["realpath"]
            model_dir_real = os.path.dirname(model_real)
            model_filename = os.path.basename(model_real)
            for field, v in (("source", model_dir_real), ("target", "/models")):
                fi = mount_field_issue(v)
                if fi:
                    raise StartFailed(f"model bind-mount {field} {fi}")
            dir_issues = bind_mount_launch_issues(model_dir_real)
            if dir_issues:
                raise StartFailed(
                    f"model bind-mount 安全检查未通过：{'；'.join(dir_issues)}")
            ctx_size = (spec.get("params") or {}).get("ctx_size")
            model_alias = (spec.get("models") or [None])[0]
            try:
                sec_info = readiness.prepare_atlasinfer_config_file(
                    self.root, rec["instance_id"],
                    data_port=cport, admin_port=admin_cport,
                    max_context=ctx_size if isinstance(ctx_size, int) else None,
                    model_id=model_alias if isinstance(model_alias, str) else None)
            except (OSError, ValueError) as exc:
                raise StartFailed(
                    f"AtlasInfer 0600 令牌配置文件准备失败：{exc}") from exc
            uid_gid = f"{os.getuid()}:{os.getgid()}"
            argv = [
                "docker", "run", "-d", "--name", name,
                "--user", uid_gid,
                "--read-only",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=512m",
                "--cap-drop=ALL",
                "--stop-timeout", "90",
                "-e", "HOME=/tmp",
                "-p", f"127.0.0.1:{port}:{cport}",
                "-p", f"127.0.0.1:{admin_port}:{admin_cport}",
                "--mount", f"type=bind,source={model_dir_real},target=/models,readonly",
                "--mount", f"type=bind,source={sec_info['realpath']},target=/run/af-secrets/serve.conf,readonly",
            ]
        else:
            argv = ["docker", "run", "-d", "--name", name, "-p",
                    f"{port}:{cport}"]
        for vol in spec.get("volumes") or []:
            source = os.path.realpath(vol["host"])
            for field, v in (("source", source), ("target", vol["container"])):
                fi = mount_field_issue(v)
                if fi:
                    raise StartFailed(f"bind-mount {field} {fi}")
            mount = f"type=bind,source={source},target={vol['container']}"
            if vol.get("ro"):
                mount += ",readonly"
            argv += ["--mount", mount]
        env = spec.get("env") or {}
        for k in sorted(env):  # 序稳定：同 spec 同命令形
            argv += ["-e", f"{k}={env[k]}"]
        # 受管 GPU 绑定：声明选入覆盖 gpu_role 的 --gpus all（R4b）
        argv += ["--gpus", f"device={value}"]
        # 受管标签（辅助声明面——DeviceRequests 才是设备绑定权威证据；
        # PR #271：追加 af.preset_id / af.preset_fingerprint 实现零猜测漂移检测）
        argv += ["--label", "af.managed=1",
                 "--label", f"af.instance={rec['instance_id']}",
                 "--label", f"af.generation={rec['generation']}",
                 "--label", f"af.device={value}"]
        pm = spec.get("preset_meta") if isinstance(spec.get("preset_meta"), dict) else None
        if pm:
            pid_lbl = pm.get("active_preset_id") or pm.get("preset_id")
            if isinstance(pid_lbl, str) and pid_lbl.strip():
                argv += ["--label", f"af.preset_id={pid_lbl.strip()}"]
            fp_lbl = pm.get("preset_fingerprint")
            if isinstance(fp_lbl, str) and fp_lbl.strip():
                argv += ["--label", f"af.preset_fingerprint={fp_lbl.strip()}"]
        if spec.get("synthetic_placeholder") or \
                spec.get("pull_policy") == "never" or \
                normalize_image_ref(spec.get("image")).startswith(
                    SYNTHETIC_IMAGE_PREFIX):
            argv += ["--pull=never"]
        if device_contract.binding_verdict(argv, None, key,
                                           form="docker")["binding"] \
                != "bound":
            if is_atlasinfer:
                readiness.cleanup_atlasinfer_config_file(self.root, rec["instance_id"])
            # 断链前置：构造终形仍不携带声明裸值 → 拒发射（可证 pre-spawn，
            # 唯一撤销面）
            raise StartFailed("发射绑定断链（--gpus 非声明裸值）——拒发射")
        argv.append(spec["image"])
        if is_atlasinfer:
            argv += ["serve", f"/models/{model_filename}",
                     "--config", "/run/af-secrets/serve.conf"]
            if isinstance(ctx_size, int) and not isinstance(ctx_size, bool) \
                    and ctx_size > 0:
                argv += ["--max-context", str(ctx_size)]

        def _block(reason: str) -> LaunchEvidenceUnknown:
            # 8188515400③：post-spawn 证据面统一 LaunchEvidenceUnknown
            #（engines 兜底翻译 pending_reclaim 409；模块级工厂同型）
            return LaunchEvidenceUnknown(
                f"{reason}——创建未知/已创建：阻断留证")

        ctx: dict = {}

        def occupancy_validator():
            """锁内证据核验（R4b 票②：容器形与进程形同 TOCTOU 闭合）。"""
            occ = self._probe_occupancy(spec=spec)
            if occ is None:
                raise host_leases.LeaseConflict(
                    "宿主占用不可观测——不抢占（锁内复核）")
            target_pids = [row["pid"] for row in occ
                           if device_contract._same_uuid(row.get("uuid"), value)]   # 目标卡口径
            verdict = device_contract.external_occupancy_verdict(
                {"compute_pids": target_pids, "managed_pids": []})
            if verdict != "clear":
                raise host_leases.LeaseConflict(
                    f"目标设备存在未收编占用（{verdict}）——不抢占"
                    "（锁内复核）")

        def launcher(_ctx):
            # 票②：reserve 成功后、launcher 前原子持久化（进程/容器共用事务）
            # 追加票①（8195600399①）：pre-spawn 确定未创建段异常统一 LNS
            try:
                self._persist_instance_record(inst_path, rec)
            except launch_txn.LaunchNotStarted:
                raise
            except Exception as exc:  # noqa: BLE001 — pre-spawn=可证未创建
                raise launch_txn.LaunchNotStarted(
                    f"pre-spawn 失败（未创建运行对象）：{exc!r}") from exc
            try:
                run = self._docker(argv, timeout=None)
            except DockerUnavailable as exc:
                raise _block(f"docker run 不可证完成：{exc.detail}") from exc
            except Exception as exc:  # noqa: BLE001 — 运行异常=创建未知
                raise _block(f"docker run 异常：{exc}") from exc
            if run.returncode != 0:
                # 非零 rc≠未创建（可能是创建后失败）——阻断留证，不 cancel
                raise _block(f"docker run 非零（exit={run.returncode}）："
                             f"{(run.stderr or '').strip()[:300]}")
            cid_out = (run.stdout or "").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", cid_out):
                raise _block("容器 ID 形不完整（非 64-hex）")
            # §3.2（Mac 8191445106 补强）：inspect 全字段核提取为同代
            # 终检函数——run 后首检 + ready 后二检（同 id/标签/端口/设备）
            def _inspect_verify():
                # Mac 同头票 8195660402②/整体层小注 A：inspect（含首/终检）
                # 按 remaining 钳——不落默认 10s 拖穿共享单调窗
                remaining = deadline - self._monotonic()
                try:
                    ins = self._docker(["docker", "inspect", "--format",
                                        "{{json .}}", name],
                                       timeout=min(_DOCKER_CMD_TIMEOUT_S,
                                                   max(0.0, remaining)))
                    if ins.returncode != 0:
                        # 原始诊断保留（R4b 票⑧）：rc≠0 也携带 stderr/stdout
                        diag = (ins.stderr or "").strip() or \
                               (ins.stdout or "").strip()
                        raise _block(
                            f"inspect 不可读（rc={ins.returncode}）"
                            f"{('：' + diag) if diag else ''}"
                            "——现场证据缺失")
                    data = json.loads(ins.stdout or "{}")
                    # 完整同代证据核共享单点（首/二/锁内同构）
                    pid = _inspect_payload_verify(
                        data, cid=cid_out,
                        expect_instance=rec["instance_id"],
                        expect_generation=rec["generation"],
                        host_port=port,
                        container_port=_container_port_of(spec),
                        device_value=value)
                except LaunchEvidenceUnknown:
                    raise
                except ValueError as exc:
                    # 核验失败=阻断留证（R4b 票⑧：诊断保留不掩蔽）
                    raise _block(str(exc)) from exc
                except Exception as exc:  # noqa: BLE001 — inspect 异常=创建未知
                    # 原始诊断保留（R4b 票⑧：不以工厂函数当异常类掩蔽）
                    raise _block(f"inspect 异常：{exc}") from exc
                holder = {"pid": pid,
                          "start_time": self._stat_reader(pid) if pid else None}
                if not host_leases._valid_holder(holder):
                    raise _block("holder start_time 不可读——身份不足")
                # 8209308884②：已核 CID 首检即入实例记录——提交前已创建
                # 容器的恢复面有持久期望身份（写失败=恢复面 defer fail-closed，
                # 不阻断发射链；提交后富集幂等重写）
                try:
                    launch_txn.save_instance_record(
                        inst_path, {**rec, "container_id": cid_out,
                                    "updated_at": self._clock()})
                except OSError:
                    pass
                return holder

            deadline = self._monotonic() + float(spec.get("ready_timeout", 60))
            holder = _inspect_verify()          # 首检（run 后）
            pid = holder["pid"]
            # 追加票②（8195600399②）：holder 算出即存事务 ctx；
            # 补充票②A/整体层小注 B：锁内 gate 完整同代核证据键
            _ctx["holder"] = holder
            _ctx["device_value"] = value
            _ctx["container_name"] = name
            _ctx["container_id"] = cid_out
            _ctx["rec"] = rec
            _ctx["container_port"] = _container_port_of(spec)
            # Mac 同头票 8195660402②：确证退场回调（首轮 onsite 起共用）——
            # 有界 inspect 节流（≈1s 一次）、timeout 钳剩余单调预算；
            # rc0 空 stdout=unknown（不得判确证）——只明确 Running=false 确证
            inspect_n = {"n": 0}

            def _container_gone() -> bool:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    return False                   # 窗尽由循环判定
                inspect_n["n"] += 1
                if inspect_n["n"] % 5 != 0:
                    return False
                try:
                    ins_g = self._docker(["docker", "inspect", "--format",
                                          "{{.State.Running}}", name],
                                         timeout=min(5.0, remaining))
                except Exception:  # noqa: BLE001 — 缺失/未知失败关闭
                    return False
                if getattr(ins_g, "returncode", 1) != 0:
                    return False
                return (ins_g.stdout or "").strip() == "false"

            # Mac 同头票 8195660402②：首轮 onsite 传确证退场——退场立即
            # 留证，不耗满窗
            self._onsite_evidence_check(pid, value, deadline=deadline,
                                        exit_check=_container_gone, spec=spec)
            self._wait_ready(engine_id, spec, deadline=deadline,
                             error_factory=LaunchEvidenceUnknown,
                             exit_check=_container_gone)
            if (is_atlasinfer or spec.get("verify_served_model") is True) \
                    and (spec.get("models") or []):
                rem_m = max(0.5, min(3.0, deadline - self._monotonic()))
                mp = readiness.probe_served_models(port, timeout_s=rem_m)
                mev = readiness.evaluate_model_evidence(
                    spec.get("models"), mp,
                    instance_id=rec["instance_id"],
                    generation=rec["generation"],
                    task=spec.get("task") or "llm")
                if mev["state"] != "matched":
                    raise _block(
                        f"目标模型未就绪（state={mev['state']}, "
                        f"served={mev.get('served_models')}）")
                ctx["model_evidence"] = mev
            if is_atlasinfer:
                # L02：管理口独立探活——降级/失联绝不阻塞数据面提交
                rem_a = max(0.5, min(2.0, deadline - self._monotonic()))
                ctx["admin_plane"] = readiness.probe_admin_plane(
                    spec.get("admin_port"), timeout_s=rem_a)
            holder2 = _inspect_verify()         # 同代终检（ready 后二检）
            # 安全扫描②：首检 holder 不可变——pid/start_time 任一变更
            # （容器重启换进程）= 同代终检失败，不悄悄接受替换进程
            if holder2["pid"] != pid or \
                    holder2["start_time"] != holder["start_time"]:
                raise _block("同代终检失败：容器进程已更替"
                             "（PID/start_time 变更）")
            holder = holder2
            pid = holder["pid"]
            # Mac 8194160325②：二检后现场占用刷新（外部同卡占用变更拒）；
            # Mac 同头票 8195660402②：共用有界确证退场
            self._onsite_evidence_check(pid, value, deadline=deadline,
                                        exit_check=_container_gone, spec=spec)
            # 迟到 commit 不晋升（恰到期 >= 拒）——TTL 面由 commit 定形
            if self._monotonic() >= deadline:
                raise LaunchEvidenceUnknown(
                    "证据/就绪窗尽——迟到 commit 不晋升（恰到期拒）")
            ctx["container_id"] = cid_out
            ctx["pid"] = pid
            ctx["holder"] = holder
            ctx["deadline"] = deadline       # 尾段闭包通道
            _ctx["deadline"] = deadline      # 事务 ctx（锁内 validator 用）
            _ctx["pid"] = pid                # 补充票②A：gate 单样本重核读
            _ctx["spec"] = spec
            return holder

        try:
            launch_txn.launch(self.lease_state_dir, root=str(self.root),
                              resource_key=key,
                              instance_id=rec["instance_id"],
                              port=port, generation=rec["generation"],
                              launcher=launcher, clock=self._clock,
                              validator=occupancy_validator,
                              commit_validator_factory=lambda c: (
                                  lambda: self._monotonic()
                                  < c.get("deadline")
                                  and self._commit_gate(c)))
        except launch_txn.CommitConflict as e:
            # 补充票①容器形同构：post-spawn 提交冲突 → pending_reclaim 409
            raise EngineOpError(
                f"{e}——提交冲突：容器已创建，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e
        except host_leases.LeaseConflict as e:
            if is_atlasinfer:
                readiness.cleanup_atlasinfer_config_file(self.root, rec["instance_id"])
            # ⑨docker 面同形映射：锁内 validator/预留冲突 → StartFailed
            raise StartFailed(str(e)) from e
        except launch_txn.LaunchNotStarted as e:
            if is_atlasinfer:
                readiness.cleanup_atlasinfer_config_file(self.root, rec["instance_id"])
            # 票②：实例身份持久化失败=可证 pre-spawn（容器零创建）——撤销
            # 预留转 StartFailed（同进程形）
            raise StartFailed(str(e)) from e
        except LaunchEvidenceUnknown as e:
            # 8188515400③容器形同构：post-spawn 证据失败（现场/_block）
            # → pending_reclaim 409，原始异常链
            raise EngineOpError(
                f"{e}——已创建容器证据不足：保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from e
        container_id = ctx["container_id"]
        # 8207054716②④：container_id 入实例记录（reconcile not-running 面
        # 的持久期望身份）——entry 摘除后恢复/收口仍可按记录核四元组；
        # 写失败=后续恢复面 defer（fail-closed 不猜），不阻断已提交运行对象
        try:
            launch_txn.save_instance_record(
                inst_path, {**rec, "container_id": container_id,
                            "updated_at": self._clock()})
        except OSError:
            pass
        # §3.2 一次性 commit：至此 lease 已提交（ready/同代终检在 commit
        # 前完成）——entry/health 此刻才发布可路由面
        entry = {"container_id": container_id, "port": port,
                 "started_at": _now(),
                 "spec_fp": rec["config_fingerprint"],   # normalized 有效配置
                 "pid": ctx["pid"], "device_key": key,
                 "device_declared": spec.get("device"),
                 "device_normalized": dev["normalized"],
                 "instance_id": rec["instance_id"],
                 "generation": rec["generation"]}
        if "model_evidence" in ctx:
            entry["model_evidence"] = ctx["model_evidence"]
        if "admin_plane" in ctx:
            entry["admin_plane"] = ctx["admin_plane"]
        # §3.2 实现票③+④+安全扫描①：两阶段发布（与进程形同构）
        try:
            health = self.probe_health(spec)
        except Exception as exc:  # noqa: BLE001 — 发布失败不掩盖
            raise EngineOpError(
                f"lease 已提交但健康探测失败（{exc!r}）——entry 不发布、"
                "不宣称健康，保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": "unknown", "pending_reclaim": True}
        try:
            self.store.set_engine(engine_id, entry)      # 阶段一：候选形
        except Exception as exc:  # noqa: BLE001 — 发布失败不掩盖
            raise EngineOpError(
                f"lease 已提交但 entry 发布失败（{exc!r}）——不可路由，"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        try:
            self.note_health(engine_id, health, spec=spec)
        except Exception as exc:  # noqa: BLE001 — 候选形保留（无残留）
            raise EngineOpError(
                f"lease 已提交但 health 记账失败（{exc!r}）——entry 保持"
                "候选形（health=unknown/pending_reclaim，无 healthy 残留），"
                "保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        entry = {**entry, "health": health}
        entry.pop("pending_reclaim", None)
        try:
            self.store.set_engine(engine_id, entry)      # 阶段二：翻转
        except Exception as exc:  # noqa: BLE001 — 翻转失败保持候选形
            with self._inflight_lock:
                self._health_cache.pop(engine_id, None)
            raise EngineOpError(
                f"lease 已提交但可路由翻转失败（{exc!r}）——entry 保持"
                "候选形（无 healthy 残留），保留待回收（R4c 处置）",
                code=PENDING_RECLAIM_CODE, http=409) from exc
        out = {"status": "started", "container_id": container_id,
               "port": port, "health": health, "device_key": key}
        if "model_evidence" in ctx:
            out["model_evidence"] = ctx["model_evidence"]
        if "admin_plane" in ctx:
            out["admin_plane"] = ctx["admin_plane"]
        return out

    def _wait_ready(self, engine_id: str, spec: dict,
                    proc: subprocess.Popen | None = None, *,
                    deadline=None, error_factory=None,
                    exit_check=None) -> None:
        """就绪门（A-ENG2，IF health_checker.py@8c9f490:28-35 同构）：ready_timeout
        内等「端口监听 ∧ probe_health==healthy」；超时 = 部署失败（StartFailed）。
        旧判据「TCP 端口监听即提交」与 IF 健康口径不一致，删除（config-lifecycle A2；
        excluded-domains A-1 同源）——health=starting 不再提交，走既有回滚。
        A-ENG4（excluded A-3）：等待窗内进程退出立即失败（不等满 ready_timeout），
        失败 detail 附引擎日志尾（IF 启动轮询 poll 立即退出 + 错误带日志尾同构）。"""
        timeout = int(spec.get("ready_timeout", 60))
        # §3.2（8191181818）：deadline 可注入（受管形与 holder/现场共享
        # 同一单调 deadline，不在 ready 重置）；缺省=legacy 自建窗
        if deadline is None:
            deadline = time.monotonic() + timeout
        factory = error_factory if error_factory is not None else StartFailed
        last = "unreachable"
        while self._monotonic() < deadline:
            if proc is not None and proc.poll() is not None:
                # §3.2：等待窗内提前退出立即留证（不空等满窗）
                raise factory(f"引擎进程启动早期退出（exit={proc.returncode}）"
                              f"{self._log_tail_block(engine_id)}")
            if exit_check is not None and exit_check():
                # Mac 8194160325③+安全扫描②：确证退场立即留证——结构化
                # 原因，不附引擎日志尾（原始诊断留授权面）
                raise factory("运行对象确证退场——立即留证")
            # Mac 同头票 8195660402②+8197805886③：probe 前窗尽立即
            # 退出——exit_check/poll 等回调可能耗尽剩余窗；检查与实参
            # 同一正值采样（不得两次采样间跨线传负 budget）
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                break
            # A-ENG5 安全评审 M2③：探测绝对截止 = 窗剩余预算——
            # 探针自身不得拖穿启动预算（多端点/慢响应累计同样受钳）
            last = self.probe_health(spec, budget=remaining)
            if last == "healthy":
                return
            time.sleep(min(0.2, max(0.0, deadline - self._monotonic())))
        reason = (f"端口 {spec['port']} 未监听" if last == "unreachable"
                  else f"端口 {spec['port']} 已监听但 HTTP 健康未就绪")
        if error_factory is not None:   # 受管形：pre-commit 留证（§3.2）
            raise error_factory(f"就绪门超时（{reason}）"
                                f"{self._log_tail_block(engine_id)}")
        raise StartFailed(f"引擎 {timeout}s 内未就绪（{reason}）"
                          f"{self._log_tail_block(engine_id)}")

    def _start_docker(self, engine_id: str, spec: dict) -> dict:
        """容器发射（块9 O3 S4；调用方持锁）。发射命令形（R-O3-1 gpu_role 映射、
        S3c-1 结构化挂载）：
        docker run -d --name af-<engine_id> -p <port>:<port>
          [--mount type=bind,source=<host>,target=<container>[,readonly]]
          [-e K=V] [--gpus all] [--pull=never] <image>。
        F-C：run 中途失败（拉取失败/端口竞态/daemon 掉线）→ StartFailed 族收场
        + docker stderr 摘要 + 账本不落 container_id（不落半态）；run 成功后
        就绪门失败同样回滚（rm 容器 + 清账本）。红线：只以 af-<engine_id> 名
        寻址自有容器。"""
        self._docker_alive()  # B5-15：CLI/daemon 缺失 fail-visible，不重试
        port = spec["port"]
        name = _container_name(engine_id)
        for vol in spec.get("volumes") or []:
            # S3d-1：发射前两字段全量校验（分隔符/空白 + container 绝对路径）
            # ——持久化 spec（升级前旧形态）绕过写侧校验也在发射面被拒
            for field in ("host", "container"):
                value = vol.get(field)
                if not isinstance(value, str) or not value \
                        or not os.path.isabs(value):
                    raise StartFailed(
                        f"bind-mount {field} 必须是非空绝对路径"
                        f"（{value!r}）")
                field_issue = mount_field_issue(value)
                if field_issue:
                    raise StartFailed(
                        f"bind-mount {field} {field_issue}")
            # S3c-2（TOCTOU）：发射时重跑同一 bind-mount denylist（写路径
            # 校验与发射之间路径可被替换）；缺省/不可解析即拒（StartFailed
            # 族收场，账本不落半态）
            issues = bind_mount_launch_issues(vol["host"])
            if issues:
                raise StartFailed(
                    f"bind-mount 安全检查未通过（{vol['host']}）："
                    f"{'；'.join(issues)}")
        argv = ["docker", "run", "-d", "--name", name, "-p",
                f"{port}:{_container_port_of(spec)}"]
        for vol in spec.get("volumes") or []:
            # S3c-1 + S3d-2 + S3e-1：结构化 --mount，source 传 realpath 结果
            # （校验对象=挂载对象）；mount_field_issue 对最终序列化的 source
            # 与 target 各跑一遍（realpath 解析名含分隔符同样拒）
            source = os.path.realpath(vol["host"])
            for field, value in (("source", source),
                                 ("target", vol["container"])):
                field_issue = mount_field_issue(value)
                if field_issue:
                    raise StartFailed(
                        f"bind-mount {field} {field_issue}")
            mount = (f"type=bind,source={source},"
                     f"target={vol['container']}")
            if vol.get("ro"):
                mount += ",readonly"
            argv += ["--mount", mount]
        env = spec.get("env") or {}
        for key in sorted(env):  # 序稳定：同 spec 同命令形
            argv += ["-e", f"{key}={env[key]}"]
        if spec.get("gpu_role") in ("exclusive", "shared"):  # R-O3-1
            argv += ["--gpus", "all"]
        if spec.get("synthetic_placeholder") or \
                spec.get("pull_policy") == "never" or \
                normalize_image_ref(spec.get("image")).startswith(
                    SYNTHETIC_IMAGE_PREFIX):
            # S3b-3 + S3c-5 + S3d-4 + S3e-2(a)（R-O3-2 供应链面收口）：
            # no-pull = 占位旗标 OR 持久字段 OR 归一后落保留命名空间——缺
            # 镜像时绝不外拉公共 registry 同名镜像
            argv += ["--pull=never"]
        argv.append(spec["image"])
        try:
            run = self._docker(argv, timeout=None)  # 拉取镜像合法耗时，不限时
        except DockerUnavailable as exc:
            raise StartFailed(f"docker run 失败：{exc.detail}") from exc
        if run.returncode != 0:
            raise StartFailed(f"docker run 失败（exit={run.returncode}）："
                              f"{(run.stderr or '').strip()[:500]}")
        container_id = (run.stdout or "").strip()
        self.store.set_engine(engine_id, {"container_id": container_id,
                                          "port": port, "started_at": _now(),
                                          "spec_fp": _spec_fp(spec)})  # Q04 D2 写点②
        try:
            self._wait_ready(engine_id, spec)
        except EngineOpError:
            self._docker(["docker", "rm", "-f", name])  # 尽力回滚（rm 失败不吞异常——
            # _docker 只对 CLI 缺失/超时抛；对象不存在按 no-op 返回）
            self.store.set_engine(engine_id, None)
            self._forget_runtime_counters(engine_id)  # S9：计数清零
            raise
        health = self.probe_health(spec)
        self.note_health(engine_id, health, spec=spec)  # S7b-2：绑身份/代
        return {"status": "started", "container_id": container_id,
                "port": port, "health": health}

    def _log_tail_block(self, engine_id: str, lines: int = 20,
                        max_chars: int = 2000) -> str:
        """引擎日志尾（A-ENG4；IF 启动失败错误带日志尾 2000 字符同构）。
        捕获面 = start 落盘的 logs/engines/<id>.log（stdout+stderr 合流）；缺失/空
        返回空串（不伪造诊断内容）。"""
        path = self.root / "logs" / "engines" / f"{engine_id}.log"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        tail = "\n".join(text.splitlines()[-lines:])[-max_chars:]
        return f"\n日志尾：\n{tail}" if tail.strip() else ""

    # ---- 健康 ----
    def probe_health(self, spec: dict, *, budget: float | None = None) -> str:
        """healthy（健康端点 200）｜starting（端口在、HTTP 未就绪）｜
        unreachable（端口不在）。进程已起 ≠ 模型就绪：三态如实。
        A-ENG5（excluded A-2）：spec.health_url 覆盖探活端点——IF 每引擎健康
        端点不同（/system_stats、自定义路径等），通用端点集覆盖不了该类引擎
        （就绪门恒判 starting）。有 health_url 只探它（IF 同构：
        cfg.health_url or 默认端点——覆盖而非追加）；缺省走既有
        (/health, /v1/models) 集不变。
        安全评审处置（块6 T9）：① 不跟随重定向（3xx=非就绪，健康判定绝不
        来自重定向目标）；② 状态检查后连接即闭（with 块收口，不排空 body）；
        ③ budget=探测绝对截止时限（秒；就绪门传 ready_timeout 剩余预算，
        累计探针耗时超预算即停——探针自身不得拖穿启动预算）；④ 畸形
        request-target（控制字符等；写入校验已拒、存量/桥写兜底）映射为
        非就绪，不逃逸回滚机制。"""
        port = spec["port"]
        if not _port_listening(port):
            return "unreachable"
        health_url = spec.get("health_url")
        paths = ((health_url,) if health_url else ("/health", "/v1/models"))
        deadline = ((time.monotonic() + float(budget))
                    if budget is not None else None)
        opener = _no_redirect_opener()
        for path in paths:
            timeout = _HEALTH_PROBE_TIMEOUT_S
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break  # 探测预算耗尽：非就绪（就绪门超时回滚收口）
                timeout = min(timeout, remaining)
            try:
                # with 块：status 检查后连接即闭（不排空 body）
                with opener.open(f"http://127.0.0.1:{port}{path}",
                                 timeout=timeout) as r:
                    if r.status == 200:
                        return "healthy"
            except (urllib.error.URLError, OSError,
                    http.client.HTTPException, ValueError):
                # HTTPError（含 3xx 拒跟随）/连接失败/畸形 request-target
                #（http.client.InvalidURL 等）→ 一律非就绪，不外逃
                continue
        return "starting"

    # ---- 停止 ----
    def stop(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            kind, owner = self.classify(engine_id, spec)
            if kind == "foreign":
                raise ForeignPort(f"端口 {spec['port']} 由 PID {owner} 持有，非 AF 自有，拒绝停止",
                                  owner_pid=owner)
            entry = self.store.read()["engines"].get(engine_id)
            if self.is_managed_object(engine_id, entry):
                # R4c-b：受管 stop 走统一回收面（§3.1 事务全序）——
                # 非 managed 直接阻断（is_managed 判 True 但面不可达时）
                return self._managed_reclaim_stop(engine_id, spec, entry,
                                                  actor="stop")
            if spec.get("type") == "docker":
                return self._stop_docker(engine_id, spec)  # 锁内
            pid = entry.get("pid") if entry else None
            if not pid or not pid_alive(pid):
                # 账本无在跑进程 → 已停（含声明被改后端口失配但进程已死的形态）
                self.store.set_engine(engine_id, None)
                self._forget_runtime_counters(engine_id)  # S9：计数清零
                if self.store.get_sleeping() == engine_id:
                    self.store.set_sleeping(None)
                return {"status": "already_stopped"}
            # 账本 pid 仍活着 = 我们 start/adopt 的进程，归我们停（T7 裁决，
            # E7 语义）：声明被改（端口失配 → classify 按声明端口判 stopped）
            # 不得使运行进程失控——只清账本不杀进程会孤儿化引擎。
            self._kill_process_group(pid, grace=10)
            self.store.set_engine(engine_id, None)
            self._forget_runtime_counters(engine_id)  # S9：计数清零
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

    def _stop_docker(self, engine_id: str, spec: dict) -> dict:
        """容器停止（调用方持锁）：docker stop（grace 10s，与进程停同宽限）→
        docker rm；容器不在跑 → already_stopped（只清账本，不发容器处置命令）。
        红线：docker 命令恒以 af-<engine_id> 名寻址自有容器。"""
        self._docker_alive()  # B5-15：CLI/daemon 缺失 fail-visible，不重试
        name = _container_name(engine_id)
        running = self._docker_inspect_running(name)
        if not running:
            self.store.set_engine(engine_id, None)
            self._forget_runtime_counters(engine_id)  # S9：计数清零
            if self.store.get_sleeping() == engine_id:
                self.store.set_sleeping(None)
            return {"status": "already_stopped"}
        r = self._docker(["docker", "stop", "-t", "10", name],
                         timeout=_DOCKER_STOP_TIMEOUT_S)
        if r.returncode != 0:
            raise EngineOpError(f"docker stop 失败（exit={r.returncode}）："
                                f"{(r.stderr or '').strip()[:300]}",
                                code="docker_stop_failed", http=502)
        self._docker(["docker", "rm", name])
        self.store.set_engine(engine_id, None)
        self._forget_runtime_counters(engine_id)  # S9：计数清零
        if self.store.get_sleeping() == engine_id:
            self.store.set_sleeping(None)
        return {"status": "stopped"}

    def _kill_process_group(self, pid: int, grace: float) -> None:
        if sys.platform == "win32":
            # Windows 不支持 POSIX killpg/SIGTERM；本地引擎在 Windows 上已不可用，
            # 严禁按裸 PID 强杀进程。
            return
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
        if sys.platform == "win32":
            from . import win_platform
            return win_platform.inspect_process(pid).get("state") == "dead"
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
            if self.is_managed_object(engine_id):
                # R4b 票③：受管对象不经旧 adopt 重写账本（写点③无
                # device_key——重写会让受管租约失去身份面）
                raise EngineOpError(
                    "受管对象：旧 adopt 面不处置——保留声明/账本/租约待回收"
                    "（R4c 受管接线）",
                    code=PENDING_RECLAIM_CODE, http=409)
            if spec.get("type") == "docker":
                # 容器归属边界 = af-<id> 名空间（classify 三态直接判定），
                # 无「外部进程收编」语义；孤儿容器由 reconcile 收敛
                raise EngineOpError("docker 引擎不支持 adopt（容器归属由名空间判定，"
                                    "孤儿容器经 reconcile 收敛）",
                                    code="adopt_not_supported_for_docker", http=400)
            kind, owner = self.classify(engine_id, spec)
            if kind == "owned":
                raise EngineOpError("already owned", code="engine_already_running", http=409)
            if kind == "stopped":
                raise EngineOpError("无进程可收编", code="engine_not_running", http=409)
            self.store.set_engine(engine_id, {"pid": owner, "port": spec["port"],
                                              "started_at": _now(), "adopted": True,
                                              "spec_fp": _spec_fp(spec)})  # Q04 D2 写点③
            return {"status": "adopted", "pid": owner}

    # ---- reconcile（R8：仅 AF 自有域） ----
    def reconcile(self, engines_cfg: dict) -> dict:
        actions: list[str] = []
        with self.lock:
            for eid, spec in engines_cfg.items():
                if spec.get("type") == "docker":
                    actions.extend(self._reconcile_docker(eid, spec))
                    continue
                entry = self.store.read()["engines"].get(eid)
                if self.is_managed_object(eid, entry):
                    # R4c-b：受管对象走统一回收面（恢复/收口/defer 维持）
                    actions.extend(
                        self._managed_reclaim_reconcile(eid, spec, entry))
                    continue
                if entry and not pid_alive(entry.get("pid")):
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

    def _reconcile_docker(self, eid: str, spec: dict) -> list[str]:
        """docker 形态 reconcile（S4）：af-<eid> 容器三态对账——running 而账本
        无 container_id = 孤儿容器（run 与账本写之间进程亡/写失败），按名空间
        红线收编（container_id 落账、容器在跑）；账本有而容器不在跑 = 陈旧账
        清除；其余 confirmed/untracked。"""
        try:
            running = self._docker_inspect_running(_container_name(eid))
        except DockerUnavailable:
            return [f"docker_unavailable: {eid} (reconcile skipped)"]
        entry = self.store.read()["engines"].get(eid)
        if self.is_managed_object(eid, entry):
            # R4c-b：受管 docker 面走统一回收面（恢复/收口/defer 维持）
            return self._managed_reclaim_reconcile(eid, spec, entry)
        if running:
            if entry and entry.get("container_id"):
                return [f"confirmed: {eid} "
                        f"(container {str(entry.get('container_id'))[:12]})"]
            cid = self._docker_container_id(_container_name(eid))
            self.store.set_engine(eid, {"container_id": cid, "port": spec["port"],
                                        "started_at": _now(), "adopted": True})
            return [f"adopted_orphan_container: {eid} (container {cid[:12]})"]
        if entry and entry.get("container_id"):
            self.store.set_engine(eid, None)
            return [f"cleared_stale_container_ledger: {eid} (container not running)"]
        return [f"untracked: {eid} (未启动)"]

    # ---- sleep/wake（R6：wake = 停 + 重部署，IF vLLM 同语义） ----
    def sleep(self, engine_id: str, spec: dict) -> dict:
        with self.lock:
            if self.is_managed_object(engine_id):
                # Mac 票 8184409413 生命周期入口：睡眠面不处置受管对象——
                # 其唯一出口 wake=kill+重部署被受管 stop 阻断，入睡前阻断
                # 避免滞留睡眠态（声明/账本/租约保留，R4c 受管接线）
                raise EngineOpError(
                    "受管对象：旧睡眠面不处置——保留声明/账本/租约待回收"
                    "（R4c 受管接线）",
                    code=PENDING_RECLAIM_CODE, http=409)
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
                class _NoRedir(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, req, fp, code, msg, headers, newurl):
                        return None
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({}), _NoRedir())
                with opener.open(req, timeout=30) as r:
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
            if self.is_managed_object(engine_id):
                # R4c-b 矩阵：受管对象 wake 维持阻断（kill+重部署=破坏性
                # 双写；睡眠/唤醒面不参与回收事务——显式入口阻断，不依赖
                # stop 抛错）
                raise EngineOpError(
                    "受管对象：wake 面阻断（kill+重部署不参与回收事务）"
                    "——声明/账本/租约保留",
                    code=PENDING_RECLAIM_CODE, http=409)
            if self.store.get_sleeping() != engine_id:
                raise EngineOpError("引擎不在睡眠态", code="engine_not_sleeping", http=409)
            self.store.set_sleeping(None)
            kind, _ = self.classify(engine_id, spec)
            if kind == "foreign":
                raise ForeignPort("进程归属异常，拒绝唤醒")
            if kind == "owned":
                self.stop(engine_id, spec)
            return self.start(engine_id, spec)

    # ---- switch（R4/R5：互斥 + idle 逃生 + A-ENG1 转移表 + exclusive 换血 + 失败回滚） ----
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
                sleeping = self.store.get_sleeping()
                owned_exclusive: list[str] = []
                owned_shared: list[str] = []
                for eid, s in engines_cfg.items():
                    if eid == target or s["gpu_role"] not in ("exclusive", "shared"):
                        continue
                    kind, _ = self.classify(eid, s)
                    if kind != "owned" or eid == sleeping:
                        continue  # 睡眠 exclusive 即释放（IF 语义，derive_gpu_mode 同规）
                    (owned_exclusive if s["gpu_role"] == "exclusive"
                     else owned_shared).append(eid)
                # 评审 F2/F3：目标态先短路——不得先停自有引擎再回滚
                kind, owner = self.classify(target, spec)
                if kind == "foreign":
                    raise ForeignPort(
                        f"切换目标端口 {spec['port']} 被 PID {owner} 持有（非 AF 账本）",
                        owner_pid=owner)
                if kind == "owned":
                    # 已激活语义（IF 同款）：目标是自有在跑引擎 → 换血收尾（exclusive
                    # 目标停其他自有 exclusive）；shared/none 目标不触碰 GPU 态
                    # （IF manager.py@8c9f490:478-480 none 走独立路径 / shared 热插拔）
                    stopped: list[str] = []
                    if spec["gpu_role"] == "exclusive":
                        for old in owned_exclusive:
                            self.stop(old, engines_cfg[old])
                            stopped.append(old)
                    return {"status": "already_active", "engine": target, "stopped": stopped}
                # A-ENG1 转移表（IF state.py@8c9f490:47-60 + manager.py@8c9f490:492-505）：
                # exclusive→shared/none 与 shared→exclusive 拒绝（409），指引先显式
                # idle/stop；旧「先停全部自有 exclusive 再启动」路径删除。
                mode = ("exclusive" if owned_exclusive
                        else ("shared" if owned_shared else "idle"))
                if mode == "exclusive" and spec["gpu_role"] != "exclusive":
                    raise EngineOpError(
                        f"GPU 处于 exclusive 模式（{', '.join(owned_exclusive)} 运行中）："
                        f"切换到 {spec['gpu_role']} 目标须先显式 switch idle"
                        "（IF 转移表 exclusive→shared/none 拒绝）",
                        code="invalid_gpu_transition", http=409)
                if mode == "shared" and spec["gpu_role"] == "exclusive":
                    raise EngineOpError(
                        f"GPU 处于 shared 模式（{', '.join(owned_shared)} 运行中）："
                        "部署 exclusive 目标须先显式 switch idle"
                        "（IF 转移表 shared→exclusive 拒绝）",
                        code="invalid_gpu_transition", http=409)
                rolled: list[str] = []
                for old in owned_exclusive:
                    self.stop(old, engines_cfg[old])
                    rolled.append(old)
                try:
                    out = self.start(target, spec)
                except (EngineOpError, OSError) as exc:
                    # S8（D7②）：裸 OSError（可执行文件缺失等 Popen 形失败）与
                    # EngineOpError 同归回滚路径——已停的 rolled 引擎先回拉再以
                    # StartFailed（带回滚明细）收场，不得逃逸 switch；回滚重启
                    # 自身的 OSError 同样记 failed 明细而非穿出。
                    detail = getattr(exc, "detail", None) or str(exc)
                    rollback = []
                    for old in rolled:
                        try:
                            self.start(old, engines_cfg[old])
                            rollback.append({"engine": old, "status": "succeeded"})
                        except (EngineOpError, OSError) as exc2:
                            rollback.append({"engine": old, "status": "failed",
                                             "detail": str(exc2)})
                    raise StartFailed(f"切换失败: {detail}",
                                      rollback=rollback) from exc
                return {"status": "started", "engine": target, "stopped": rolled,
                        **({"pid": out["pid"]} if "pid" in out else
                           {"container_id": out["container_id"]})}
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

    # ---- idle 到期归还（S9，D7②；F-B 采入） ----
    def reap_idle_once(self, engines_cfg: dict, *, now=None,
                       cancelled=None) -> list[str]:
        """扫描一轮 idle_timeout_s 到期的 owned 引擎并走既有 stop（显存/内存
        全归还）。到期条件 = owned ∧ 无在途请求 ∧ 距 last_activity（F-B 零
        流量口径：无记账自 started_at 起算）超时。
        S9b-加1：在途复查 + last_activity 复查 + draining 置位 = _inflight_lock
        单次原子转移（「查空→新请求进入→仍被 stop」竞态闭合）；锁释放后才做
        慢操作（stop）。S9b-3：draining 期间新请求按未就绪改道；stop 失败清
        标记下轮重试幂等。S9b-5：cancelled（Event）置位后扫描即收手，不再
        发起破坏性 stop。"""
        stopped: list[str] = []
        # 扫描④：reaper 结构化错误面（engine/error 可见不静默——调用方
        # 可观测受阻引擎与原因；轮询重试幂等语义不变）
        self.last_reap_errors = {}
        now = self._clock() if now is None else now
        for eid, spec in engines_cfg.items():
            if cancelled is not None and cancelled.is_set():
                break  # S9b-5：协作式取消
            if not isinstance(spec, dict):
                continue
            timeout = spec.get("idle_timeout_s")
            if not isinstance(timeout, int) or isinstance(timeout, bool) \
                    or timeout < 1:
                continue  # 未声明/非法 → 不参与到期归还
            try:
                kind, _ = self.classify(eid, spec)
            except EngineOpError:
                continue  # 不可观测（探针/docker 不可用）：本轮跳过
            if kind != "owned":
                continue
            started_epoch = self._started_epoch(eid)  # 锁外预读 fallback 起点
            if cancelled is not None and cancelled.is_set():
                break  # S9b-5：破坏性动作前最后一查
            # S9b-加1：原子转移——在途计数 + last_activity 复查与 draining
            # 置位在同一 _inflight_lock 临界区内完成
            with self._inflight_lock:
                if self._inflight.get(eid, 0) > 0:
                    continue  # F-B ①：在途增量 → 本轮放弃
                last = self._last_activity.get(eid)
                if last is None:
                    last = started_epoch
                if last is None or (now - last) < timeout:
                    continue  # 未到期（无起点证据保守不归还）
                self._draining.add(eid)  # S9b-3：判停即改道新请求
            try:
                if cancelled is not None and cancelled.is_set():
                    break  # S9b-5：置位与 stop 之间取消（finally 清标记）
                self.stop(eid, spec)  # 慢操作在原子转移锁外；互斥由 stop 自取
                stopped.append(eid)
            except EngineOpError as exc:
                # 扫描④：结构化可见（engine/error/code）不静默
                self.last_reap_errors[eid] = {
                    "error": str(exc)[:300], "code": exc.code}
                continue  # 到期 stop 失败：记账下轮重试幂等
            except Exception as exc:  # noqa: BLE001 — reaper 面不外抛
                self.last_reap_errors[eid] = {
                    "error": repr(exc)[:300], "code": "unexpected"}
                continue
            finally:
                # stop 完成（成/败）或取消：解除改道（成功时 _forget 已先清）
                with self._inflight_lock:
                    self._draining.discard(eid)
        return stopped

    def _idle_elapsed_exceeds(self, eid: str, now: float,
                              timeout_s: int) -> bool:
        last = self._last_activity.get(eid)
        if last is None:
            # F-B 零流量口径：无 last_activity 自账本 started_at 起算
            started = self._started_epoch(eid)
            if started is None:
                return False  # 无起点证据：保守不归还（不猜）
            last = started
        return (now - last) >= timeout_s

    def _started_epoch(self, eid: str) -> float | None:
        entry = self.store.read()["engines"].get(eid)
        raw = (entry or {}).get("started_at")
        if not isinstance(raw, str):
            return None
        try:
            return datetime.fromisoformat(raw).timestamp()
        except ValueError:
            return None

    # ---- 视图 ----
    def view(self, engines_cfg: dict) -> dict:
        engines = {}
        for eid, spec in engines_cfg.items():
            try:
                kind, pid = self.classify(eid, spec)
            except EngineOpError:
                # S4：docker CLI/daemon 缺失（DockerUnavailable）与探针失败
                #（ProbeError）同面——视图不可观测 ≠ 判 stopped，按 unknown 呈现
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
            entry_row = self.store.read()["engines"].get(eid) or {}
            model_ev = entry_row.get("model_evidence")
            if kind == "owned" and health == "healthy" and model_ev is None \
                    and (spec.get("models") or []):
                # P2 共用证据（旧 Docker/NInfer 与普通引擎同样展示有界 served model 观测，
                # 不改变存量路由判据）
                mp = readiness.probe_served_models(spec["port"], timeout_s=1.0)
                model_ev = readiness.evaluate_model_evidence(
                    spec.get("models"), mp,
                    instance_id=entry_row.get("instance_id"),
                    generation=entry_row.get("generation"),
                    task=spec.get("task") or "llm")
            row_view = {
                "type": spec["type"], "models": spec["models"], "port": spec["port"],
                "gpu_role": spec["gpu_role"], "ownership": kind,
                "pid": pid, "health": health,
                "error": error_now,  # R7：连续 5 次失败仅标 error（watchdog 不进 0.1.3）
                "sleep_supported": bool((spec.get("sleep") or {}).get("enabled")),
                "sleeping": self.store.get_sleeping() == eid,
                # Q04 D2：接管证据三值——owned∧有指纹 → 对照当前声明（drift=需重启
                # 真值）；无指纹（升级前存量/adopted 前代）→ unknown（不假报）；
                # 非 owned → unknown（无运行声明可言）
                "spec_match": self._spec_match(eid, spec, kind),
            }
            if model_ev is not None:
                row_view["model_evidence"] = model_ev
            if entry_row.get("admin_plane") is not None:
                row_view["admin_plane"] = entry_row["admin_plane"]
            if entry_row.get("metal_evidence") is not None:
                row_view["metal_evidence"] = entry_row["metal_evidence"]
            engines[eid] = row_view
        return {"engines": engines, "switch_target": self.switch_target}

    def _spec_match(self, eid: str, spec: dict, kind: str) -> str:
        if kind != "owned":
            return "unknown"
        entry = self.store.read()["engines"].get(eid) or {}
        fp = entry.get("spec_fp")
        if not fp:
            return "unknown"  # 升级前存量：不假报 drift（评审必修①）
        if entry.get("device_key"):
            # 受管形（R4b 指纹统一）：entry.spec_fp=normalized 有效配置指纹
            # ——声明漂移（原始 device 文本）面在此暴露；index→uuid 解析漂移
            # 由发射沿重解析+换代暴露（view 面无探针，台账 Ruling）。
            # 8188515400①：同义大小写不构成漂移——uuid 比较走 canonical
            # 规范形（GPU- 前缀保留+hex 全小写），其余字段精确比较
            if not device_contract._device_decl_equal(
                    spec.get("device"), entry.get("device_declared")):
                return "drift"
            norm = {**spec, "device": entry.get("device_normalized")}
            return "match" if fp == launch_txn.canonical_fingerprint(norm) \
                else "drift"
        return "match" if fp == _spec_fp(spec) else "drift"

    # ---- Q04 D1：restart 原子动作（mgr 内 stop→start 组合，语义全继承） ----
    def restart(self, engine_id: str, spec: dict) -> dict:
        """restart = stop（幂等：already_stopped 继续）→ start（就绪门/秒退快失败/
        回滚/docker/foreign 拒绝全继承）；RLock 同线程重入（switch/wake 同面）；
        start 失败=既有 StartFailed 契约上抛（含日志尾），账本无残留。单一 verdict
        status="restarted"（stop/start 明细并入 extra 键）。"""
        with self.lock:
            stopped = self.stop(engine_id, spec)
            res = self.start(engine_id, spec)
            out = dict(res)
            out["status"] = "restarted"
            out["previous"] = stopped.get("status") if isinstance(stopped, dict) else None
            return out

    # ---- GPU 派生 + VRAM 尽力读取（R3） ----
    def derive_gpu_mode(self, engines_cfg: dict) -> tuple[str, dict]:
        exclusive, shared = [], []
        sleeping = self.store.get_sleeping()
        for eid, spec in engines_cfg.items():
            try:
                kind, _ = self.classify(eid, spec)
            except EngineOpError:
                continue  # docker 不可用/探针失败：不可观测不进 GPU 派生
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


IDLE_REAPER_INTERVAL_S = 30.0  # S9：到期扫描间隔常量（轻量定时线程）


class IdleReaper:
    """idle_timeout_s 到期归还 reaper（S9，D7②）。轻量定时线程——随
    GatewayServer 生命周期启停（make_server 启动、server_close 停止）；拍间
    不假设既有周期循环。扫描逻辑在 EngineManager.reap_idle_once（测试可直驱
    + 注入时钟）；本类只负责节拍与异常收口（探测线程绝不带崩网关）。"""

    def __init__(self, mgr: "EngineManager",
                 interval_s: float = IDLE_REAPER_INTERVAL_S):
        self.mgr = mgr
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="engine-idle-reaper")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — 扫描线程绝不带崩网关
                pass

    def tick(self) -> list[str]:
        """手动驱动一拍（测试/诊断入口）：读 engines 配置快照后扫描。"""
        return self.mgr.reap_idle_once(
            config.read_engines(self.mgr.root)["engines"],
            cancelled=self._stop)  # S9b-5：协作式取消贯穿扫描

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())


class EngineHealthMonitor:
    """引擎健康周期采集（S7，F-A 定稿三条）：独立节拍线程——绝不在数据面/
    build_runtime_view 调用点现做探活（I13 同纪律：热路径不得逐请求同步支付；
    本类 tick/probe_once 为节拍面，测试可手动驱动）。只探 owned 引擎（非自有
    端口上的外来服务不进健康账）；probe 复用既有 budget 语义（单拍总预算
    分摊到逐引擎剩余窗）；探活不可达/超时/异常 → unhealthy（F-A②，fail-safe
    不吸流）。engine_states.health 为快照读（mgr 缓存）——路由决策容忍一个
    采集节拍的时滞（F-A③）。prober 可注入（测试）。"""

    def __init__(self, mgr: "EngineManager", *, interval_s: float = 30.0,
                 budget_s: float = 5.0, prober=None):
        self.mgr = mgr
        self.interval_s = interval_s
        self.budget_s = budget_s
        self._prober = prober if prober is not None else self._probe_engine
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cursor = 0  # S7b-1：轮转游标（预算耗尽不永久跳过同一批）

    def start(self) -> None:
        self._stop.clear()
        # S7b-1：启动即首轮扫描（同步、有界）——boot 时 owned 引擎立即入账，
        # 池就绪门不因「尚未扫到」长期放空
        try:
            self.tick()
        except Exception:  # noqa: BLE001 — 首轮失败交周期拍重试
            pass
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="engine-health")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — 采集线程绝不带崩网关
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def tick(self) -> dict[str, str]:
        """采集一拍（配置读取 + 扫描；测试/诊断可手动驱动）。"""
        return self.probe_once(config.read_engines(self.mgr.root)["engines"])

    def probe_once(self, engines_cfg: dict) -> dict[str, str]:
        """单拍扫描：逐引擎 classify → owned 才探（budget=单拍绝对 deadline，
        S7b-4：超时后到达的结果不入账；S7b-1：轮转游标——预算耗尽不得永久
        跳过同一批引擎）。返回本拍记入的健康态（不读 mgr 内部缓存）。"""
        items = [(eid, s) for eid, s in engines_cfg.items()
                 if isinstance(s, dict)]
        noted: dict[str, str] = {}
        if not items:
            return noted
        deadline = time.monotonic() + self.budget_s
        start_idx = self._cursor % len(items)
        for offset in range(len(items)):
            eid, spec = items[(start_idx + offset) % len(items)]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break  # 单拍预算耗尽：游标已指向下一拍起点
            try:
                kind, _ = self.mgr.classify(eid, spec)
            except EngineOpError:
                # 不可观测（探针/docker 不可用）→ 不吸流（F-A② fail-safe）
                self.mgr.note_health(eid, "unhealthy", spec=spec)
                noted[eid] = "unhealthy"
                self._cursor = (start_idx + offset + 1) % len(items)
                continue
            if kind != "owned":
                self._cursor = (start_idx + offset + 1) % len(items)
                continue
            # Mac 同头票 8195660402①：采集拍同源准入——受管未完整发布
            # （reserved/候选形/待回收/跨代）不探不记 healthy（采集拍不
            # 开门；快照面随 note 收 non-ready，池门同源闭合）
            if not self.mgr.admission_ready(eid):
                self.mgr.note_health(eid, "unhealthy", spec=spec)
                noted[eid] = "unhealthy"
                self._cursor = (start_idx + offset + 1) % len(items)
                continue
            # S7b-3：docker 形态先核验容器实际发布端口映射 == spec 端口——
            # 不可核验/不符 → 跳过 HTTP 探测记 not-ready
            if spec.get("type") == "docker":
                ports = self.mgr.docker_published_ports(
                    eid, spec, timeout=max(0.5, min(10.0, remaining)))
                if ports is None or f"{spec.get('port')}/tcp" not in ports:
                    self.mgr.note_health(eid, "unhealthy", spec=spec)
                    noted[eid] = "unhealthy"
                    self._cursor = (start_idx + offset + 1) % len(items)
                    continue
            try:
                state = self._prober(eid, spec, deadline - time.monotonic())
            except Exception:  # noqa: BLE001 — 探活异常按非就绪收口
                state = "unhealthy"
            late = time.monotonic() >= deadline
            self._cursor = (start_idx + offset + 1) % len(items)
            if late:
                break  # S7b-4：超时后到达的结果不入账（游标已推进）
            if state not in ("healthy", "starting"):
                state = "unhealthy"  # unreachable/未知形 → 统一非就绪词汇
            self.mgr.note_health(eid, state, spec=spec)
            noted[eid] = state
        return noted

    def _probe_engine(self, eid: str, spec: dict, budget: float) -> str:
        return self.mgr.probe_health(spec, budget=budget)


def read_nvidia_smi(timeout: float = 5.0) -> dict:
    """nvidia-smi 尽力读取；不可用 → source=unavailable，数值 null（不伪造）。

    timeout 可调（终审 I13）：观测热路径（/api/status 能力门控）用短预算，
    引擎域面板（/api/gpu）保留全预算。"""
    import shutil
    binary = shutil.which("nvidia-smi")
    if not binary:
        return {"source": "unavailable"}
    try:
        out = subprocess.run(
            [binary, "--query-gpu=memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=timeout)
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
