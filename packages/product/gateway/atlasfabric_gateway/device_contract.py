"""本地推理 P1 · R4a 设备/持有者/回收证据契约（整体层 8179669896 六边界
+ F4 comment-8179641916 增补，分段裁决）。纯契约与失败关闭——**零接线**：
不接发射/回收路径、不改存量 legacy 引擎语义（R4b 发射链 / R4c 回收
verifier+旧入口归一按段送审）。

六边界定形（测试钉死，test_device_contract.py）：
①资源键=spec 声明设备身份（uuid 直声明 / index 经有界采集记录解析同键——
  UUID 与整数 index 分开解析，nvidia-smi 行号不当 Docker device/CUDA 序号；
  映射缺证/重名/空声明=unknown 拒发射）；**无声明不得默认首卡**（GPU 宿主
  上无声明 → 键 None 且探测零发起）。
②显式 selector 贯穿：规范化 selector（类型+值）入指纹（R4b 接线时归一形
  随实例身份落账）；发射 argv/env 须含同键 selector（binding_in_launch
  失败关闭——`--gpus device=<key>` 两形或 CUDA_VISIBLE_DEVICES 精确项）。
③holder 双核=PID+系统启动时间（复用→unknown；缺省 PID-only 不构成完整
  回收证据——RED-3 resolve/reconcile 的接线约束）。
④容器身份=ID+受管标签（af.managed/af.instance/af.generation）+端口，
  缺任一/mismatch → unknown（容器孤儿零信任）。
⑤回收=旧实例退出与资源可用**两独立证据同时成立**（资源可用须 ≥2 独立探针
  一致；端口 free/无 compute/gpu_signal none 单独均不证明空闲）。

本模块纯标准库；探针 runner/exists/stat_reader 全注入（生产接线在
R4b/R4c；缺省实现仅 Linux /proc 形，非 Linux 落 unknown 不猜测）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

from .host_leases import _legal_timevalue

UNIFIED_MEMORY_DOMAIN = "darwin-unified-memory"
_DEVICE_UUID_RE = None  # lazy：re 编译一次


def is_valid_device_uuid(u) -> bool:
    """声明 UUID 语法白名单（R4b 票④）：NVIDIA canonical 形
    ``GPU-<8-4-4-4-12 hex>``；代词（all/void）与裸序号一概非法——
    越宽的声明面=越宽的独占租约面，fail-closed。"""
    global _DEVICE_UUID_RE
    if not (isinstance(u, str) and u):
        return False
    if _DEVICE_UUID_RE is None:
        import re
        _DEVICE_UUID_RE = re.compile(
            r"^GPU-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
            r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
    return _DEVICE_UUID_RE.fullmatch(u) is not None
_PID_MAX = 4194304


def canonicalize_device_uuid(u: str) -> str:
    """声明/观测 UUID 规范形（8188515400①，实机 nvidia-smi 实出小写 hex）：
    GPU- 前缀保留 + hex 全小写——键/指纹/carrier 统一规范形；证据比较面
    另用 _same_uuid casefold 双向免疫。"""
    return "GPU-" + u[4:].lower() if u.startswith("GPU-") else u


def _device_decl_equal(a, b) -> bool:
    """device 声明同义比较（8188515400①：legacy entry 同义大小写不构成
    漂移）：uuid 侧 canonical 规范形比较；非 dict/字段缺失=不等（漂移）；
    index 侧整数精确比较。"""
    if a is b:
        return True
    if not isinstance(a, dict) or not isinstance(b, dict):
        return a == b
    if set(a) != set(b):
        return False
    for k in a:
        va, vb = a[k], b[k]
        if k in ("uuid",) and isinstance(va, str) and isinstance(vb, str):
            if not _same_uuid(canonicalize_device_uuid(va.strip()),
                              canonicalize_device_uuid(vb.strip())):
                return False
        elif va != vb:
            return False
    return True


def _same_uuid(a, b) -> bool:
    """UUID 同义比较（8188515400①）：大小写不敏感——声明/观测/载体/标签
    四面（gate/onsite/others/DeviceRequests）casefold 双向免疫。"""
    return (isinstance(a, str) and isinstance(b, str)
            and a.strip().casefold() == b.strip().casefold())

__all__ = ["UNIFIED_MEMORY_DOMAIN", "is_valid_device_uuid", "canonicalize_device_uuid", "spec_device_key", "selector_value", "binding_verdict",
           "binding_in_launch", "external_occupancy_verdict", "stat_start_time",
           "holder_verdict", "container_verdict", "resource_available_verdict",
           "reclaim_verdict", "reclaim_identity_verdict",
           "darwin_budget_verdict", "darwin_process_release_verdict"]


def spec_device_key(spec, *, runner=None, platform=None) -> dict:
    """spec 设备声明 → 资源键（失败关闭）。返回 {"key", "reason",
    "normalized"}——normalized 含规范化 selector 类型与值（R4b 接线时随
    实例身份落账、进指纹）。无声明 → key=None（**不得默认首卡**）。
    platform 缺省取 sys.platform；darwin 上 uuid/index 声明显式 unsupported
    （Mac 票 8184409413：P1 受管发射 selector 仅服务 Linux CUDA，Mac 支=
    统一内存单一资源域，独立段接线；engines 白名单消费面据此拒发射，
    不落 legacy、不宣称 Mac 受管发射已通）。"""
    runner = runner if runner is not None else subprocess.run
    platform = platform if platform is not None else sys.platform
    if not isinstance(spec, dict) or "device" not in spec:
        return {"key": None, "reason": "no_device_declaration",
                "normalized": None}
    dev = spec["device"]
    if dev is None or not isinstance(dev, dict) or not dev:
        # 票①（8186073205）：device 键在即声明意图——present 非 dict/null/
        # 空 {} = malformed 拒发射，不得当「无声明」滑入 legacy 裸跑
        return {"key": None, "reason": "malformed_declaration",
                "normalized": None}
    domain = dev.get("domain")
    if domain is not None:
        if domain != UNIFIED_MEMORY_DOMAIN:
            return {"key": None, "reason": "malformed_declaration",
                    "normalized": None}
        if platform != "darwin":
            return {"key": None, "reason": "unified_memory_domain_darwin_only",
                    "normalized": None}
        # 不得同时混用 CUDA selector 与统一内存域
        if "uuid" in dev or "index" in dev:
            return {"key": None, "reason": "malformed_declaration",
                    "normalized": None}
        peak = dev.get("peak_memory_bytes")
        if peak is None and isinstance(spec.get("peak_memory_mb"), int) \
                and not isinstance(spec.get("peak_memory_mb"), bool):
            peak = spec["peak_memory_mb"] * 1024 * 1024
        if isinstance(peak, bool) or not isinstance(peak, int) or peak <= 0:
            return {"key": None, "reason": "malformed_declaration",
                    "normalized": None}
        return {
            "key": UNIFIED_MEMORY_DOMAIN,
            "reason": "declared_unified_memory",
            "normalized": {"selector": "domain",
                           "domain": UNIFIED_MEMORY_DOMAIN,
                           "peak_memory_bytes": peak},
        }
    if platform == "darwin":
        # Mac 票 8184409413：uuid/index selector 仅服务 Linux CUDA；darwin
        # 声明 unsupported 失败关闭（engines 消费面拒发射，不落 legacy）
        return {"key": None, "reason": "device_selector_unsupported_on_darwin",
                "normalized": None}
    uuid_ = dev.get("uuid")
    if uuid_ is not None:
        # uuid 直声明（与 index 分开解析）；语法白名单+代词独立拒绝
        # （R4b 票④：CUDA_VISIBLE_DEVICES=all 可把整宿主 GPU 绑进一份租约）
        if not (isinstance(uuid_, str) and is_valid_device_uuid(uuid_.strip())):
            return {"key": None, "reason": "malformed_declaration",
                    "normalized": None}
        u = canonicalize_device_uuid(uuid_.strip())
        return {"key": f"gpu:{u}", "reason": "declared_uuid",
                "normalized": {"selector": "uuid", "uuid": u}}
    idx = dev.get("index")
    if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
        return {"key": None, "reason": "malformed_declaration",
                "normalized": None}
    # index → 稳定 UUID 映射：只认有界采集记录中的整数 index 行；行号不作
    # Docker device / CUDA 序号；映射缺证/重名 → unknown 拒发射
    try:
        proc = runner(["nvidia-smi", "--query-gpu=index,uuid",
                       "--format=csv,noheader"], capture_output=True,
                      text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {"key": None, "reason": "index_unresolved",
                "normalized": None}
    if getattr(proc, "returncode", None) != 0:
        return {"key": None, "reason": "index_unresolved",
                "normalized": None}
    out = getattr(proc, "stdout", "") or ""
    matches = []
    for ln in out.splitlines():
        if not ln.strip():
            continue
        parts = [c.strip() for c in ln.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        try:
            row_index = int(parts[0])
        except ValueError:
            continue                    # 非整数行不构成映射记录
        if row_index == idx:
            matches.append(parts[1])
    if len(matches) > 1:
        return {"key": None, "reason": "index_ambiguous",
                "normalized": None}
    if not matches or not matches[0]:
        return {"key": None, "reason": "index_unresolved",
                "normalized": None}
    u = matches[0]
    # F4 R4b 增补：index 查询返回的 UUID 与直声明同白名单——非 canonical
    # 形（如 MIG 标识）不入键，失败关闭
    if not is_valid_device_uuid(u):
        return {"key": None, "reason": "index_unresolved",
                "normalized": None}
    u = canonicalize_device_uuid(u)
    return {"key": f"gpu:{u}", "reason": "declared_index_resolved",
            "normalized": {"selector": "index", "uuid": u,
                           "declared_index": idx}}


def selector_value(key):
    """内部资源键 → 发射 carrier 裸值（F4 R4b 钉①：`gpu:` 前缀仅内部资源
    键，carrier 在发射沿就投影裸 UUID，不等真机）。统一内存域键无裸值 →
    None；无前缀键原样直通。"""
    if not (isinstance(key, str) and key):
        return None
    if key == UNIFIED_MEMORY_DOMAIN:
        return None
    if key.startswith("gpu:"):
        v = key[4:]
        return v or None
    return key


def binding_verdict(argv, env, key, *, form=None) -> dict:
    """发射绑定证据（Mac 设计票 8179757548 + F4 R4b 钉②权威面分形）。

    form：None=自动（argv 含 `--gpus` → docker，否则 process）；docker 形
    **权威=argv `--gpus device=<裸值>`**（两形）——容器内
    NVIDIA_VISIBLE_DEVICES 由 runtime 注入序号属**合法共现不断链**，但 nvd
    意图载体在而 --gpus 缺=断链（绑定意图无独占绑定）；process 形**权威=
    CUDA_VISIBLE_DEVICES 精确单值=裸值**（nvd 非权威面——在而 CUDA 缺=
    断链）。载体错键/语义代词（all/void/裸序号/他设备）=断链；零载体=
    unverifiable（无证据，不猜）。返回 {"binding": bound|broken|
    unverifiable, "carriers": [...]}。"""
    value = selector_value(key)
    if not value:
        return {"binding": "unverifiable", "carriers": []}
    if form is None:
        form = "docker" if isinstance(argv, (list, tuple)) and any(
            isinstance(a, str) and a.startswith("--gpus") for a in argv) \
            else "process"
    carriers: list = []
    broken = False
    has_authoritative = False
    if form == "docker":
        if isinstance(argv, (list, tuple)):
            for i, a in enumerate(argv):
                if not isinstance(a, str):
                    continue
                if a == "--gpus":
                    val = argv[i + 1] if i + 1 < len(argv) else None
                    carriers.append("docker_gpus")
                    has_authoritative = True
                    if not (isinstance(val, str)
                            and val.strip().startswith("device=")
                            and _same_uuid(val.strip()[7:], value)):
                        broken = True
                elif a.startswith("--gpus="):
                    carriers.append("docker_gpus")
                    has_authoritative = True
                    if not (a.startswith("--gpus=device=")
                            and _same_uuid(a[len("--gpus=device="):],
                                           value)):
                        broken = True
        if isinstance(env, dict) and "NVIDIA_VISIBLE_DEVICES" in env:
            carriers.append("nvidia_visible_devices")
            if not has_authoritative:
                broken = True        # 绑定意图无独占 argv 绑定
    else:  # process
        if isinstance(env, dict) and "CUDA_VISIBLE_DEVICES" in env:
            carriers.append("cuda_visible_devices")
            has_authoritative = True
            val = env.get("CUDA_VISIBLE_DEVICES")
            if not _same_uuid(val, value):
                broken = True
        if isinstance(env, dict) and "NVIDIA_VISIBLE_DEVICES" in env:
            carriers.append("nvidia_visible_devices")
            if not has_authoritative:
                broken = True        # nvd 非权威面：意图在权威缺
    if broken:
        return {"binding": "broken", "carriers": carriers}
    if carriers and has_authoritative:
        return {"binding": "bound", "carriers": carriers}
    if carriers:
        return {"binding": "broken", "carriers": carriers}
    return {"binding": "unverifiable", "carriers": []}


def binding_in_launch(argv, env, key) -> bool:
    """显式 selector 贯穿核验（失败关闭）：仅 binding_verdict == bound 为
    True——断链（broken）与无证据（unverifiable）一律 False。"""
    if not (isinstance(key, str) and key):
        return False
    return binding_verdict(argv, env, key)["binding"] == "bound"


def stat_start_time(pid, *, platform=None, runner=None):
    """进程实例启动时间（holder 双核证据源，单一事实源）：
    Linux —— /proc/<pid>/stat 字段 22（starttime，clock ticks → 秒）；
    darwin —— `ps -p <pid> -o lstart=`（本地墙钟 → epoch 秒；Mac 票
    8184409413 阻塞①，测试注入 runner/platform 不依赖真机）。
    不可读/畸形/其他平台 → None（unknown 不猜）。发射记账与 holder
    核验/resolve/reconcile 共用本源；秒级精度平台差在 R4c verifier 以
    argv/身份复核补偿。"""
    # PID 形白名单先行（Mac 票 8185168657，复用 holder 形）：非 bool int
    # ∈ [1, _PID_MAX]——bool/非 int/越界一律 None 且采集面零调用
    #（int(True)=1 会变 `ps -p 1` 探测 init）
    if (not isinstance(pid, int) or isinstance(pid, bool)
            or not 1 <= pid <= _PID_MAX):
        return None
    platform = platform if platform is not None else sys.platform
    if platform.startswith("linux"):
        return _default_stat_start_time(pid)
    if platform == "darwin":
        runner = runner if runner is not None else subprocess.run
        try:
            # PID 形 + 显式列形 + LC_ALL=C（整体层 8185042524：lstart 文本
            # 格式随 locale 漂移会打断 strptime——C 固定列式）
            proc = runner(["ps", "-p", str(int(pid)), "-o", "lstart="],
                          capture_output=True, text=True, timeout=5,
                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                               "LC_ALL": "C"})
            out = (getattr(proc, "stdout", "") or "").strip()
            if getattr(proc, "returncode", None) != 0 or not out:
                return None
            return time.mktime(
                time.strptime(" ".join(out.split()),
                              "%a %b %d %H:%M:%S %Y"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return None


def _parse_proc_stat(text, clk):
    """/proc/<pid>/stat 字段 22 解析（纯函数，可测）：comm 含空格/括号时
    rpartition(')') 后取 starttime；clk<=0/畸形 → None。"""
    try:
        fields = text.rpartition(")")[2].split()
        ticks = int(fields[19])          # 字段 22（1 基）去掉 pid/comm 后
        return ticks / clk if clk > 0 else None
    except (IndexError, ValueError, TypeError):
        return None


def external_occupancy_verdict(evidence) -> str:
    """外部/legacy 占用判定：compute 观测含非受管 pid → occupied（**无受管
    行不豁免**——分配与回收都拒绝）；无 compute 记录 → clear；观测失败/
    缺证据/畸形 → unknown。资源可用合成（resource_available_verdict）须
    并入本 verdict 的 clear。"""
    if not isinstance(evidence, dict) or "compute_pids" not in evidence:
        return "unknown"
    cp = evidence.get("compute_pids")
    if cp is None:
        return "unknown"
    if not isinstance(cp, (list, tuple)):
        return "unknown"
    if "managed_pids" not in evidence:
        return "unknown"
    mp = evidence.get("managed_pids")
    if mp is None or not isinstance(mp, (list, tuple)):
        return "unknown"                # R4a 票②：形状非法即 unknown（不静默空集）
    managed = set()
    for p in mp:
        if isinstance(p, bool) or not isinstance(p, int):
            return "unknown"
        managed.add(p)
    for p in cp:
        if isinstance(p, bool) or not isinstance(p, int):
            return "unknown"            # 观测畸形不猜
        if p not in managed:
            return "occupied"
    return "clear"


def _default_exists(pid) -> bool | None:
    if sys.platform == "win32":
        from . import win_platform
        st = win_platform.inspect_process(pid).get("state")
        if st == "alive":
            return True
        if st == "dead":
            return False
        return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return None


def _default_stat_start_time(pid):
    """Linux /proc/<pid>/stat 字段 22（starttime，clock ticks → 秒）；
    不可读 → None（unknown，不猜测）。"""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            text = f.read()
        clk = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError):
        return None
    return _parse_proc_stat(text, clk)


def holder_verdict(pid, start_time, *, exists=None, stat_reader=None) -> str:
    """PID+系统启动时间双核：alive=进程在且 start_time 一致；exited=不在；
    unknown=PID 复用（同 PID 异 start_time）/探测失败/形状非法——不构成
    占用或回收证据（缺省 PID-only 探测不完整，见 _default_liveness 接线
    约束）。"""
    if (not isinstance(pid, int) or isinstance(pid, bool)
            or not 1 <= pid <= _PID_MAX
            or not _legal_timevalue(start_time)):
        return "unknown"
    exists = exists if exists is not None else _default_exists
    stat_reader = stat_reader if stat_reader is not None \
        else _default_stat_start_time
    ex = exists(pid)
    if ex is False:
        return "exited"
    if ex is not True:
        return "unknown"
    st = stat_reader(pid)
    if not _legal_timevalue(st) or st != start_time:
        return "unknown"
    return "alive"


def container_verdict(container_id, labels, port, *, expect_instance=None,
                      expect_generation=None, expect_port=None) -> str:
    """容器身份核验：ID+受管标签（af.managed/af.instance/af.generation）+
    端口比对（R4a 票①：expect_port 与实际端口/绑定证据比较，缺任一/
    mismatch → unknown；容器孤儿零信任；外部无标签容器不误伤，归调用方
    按名空间既有语义处置）。"""
    if not (isinstance(container_id, str) and container_id.strip()):
        return "unknown"
    if not isinstance(port, int) or isinstance(port, bool) or port <= 0:
        return "unknown"
    if (not isinstance(expect_port, int) or isinstance(expect_port, bool)
            or port != expect_port):
        return "unknown"
    if not isinstance(labels, dict):
        return "unknown"
    if str(labels.get("af.managed", "")).strip().lower() not in ("1", "true"):
        return "unknown"
    if not (isinstance(expect_instance, str) and expect_instance):
        return "unknown"
    if labels.get("af.instance") != expect_instance:
        return "unknown"
    gen = labels.get("af.generation")
    try:
        gen_i = int(str(gen))
    except (TypeError, ValueError):
        return "unknown"
    if (not isinstance(expect_generation, int)
            or isinstance(expect_generation, bool)
            or gen_i != expect_generation):
        return "unknown"
    return "verified"


def resource_available_verdict(probes) -> str:
    """资源可用 verdict（R4c-a 修复① 8200220493：结构化观测+source 身份）：
    probes=[{"source": 唯一非空 str, "free": bool|None}, ...]——任一确定
    False → occupied（先于 unknown，与文档一致）；≥2 **异源**（source 互
    异）全部 True 才 available；缺 source/空 source/source 重复（同源改键
    名不得通过——判异依据是 source 非键名）/free 非 bool 非 None（读取失
    败=free=None）/非 dict 项/非列表/单源 → unknown。端口 free/无 compute/
    gpu_signal none 单独均不构成空闲证据。"""
    if not isinstance(probes, (list, tuple)):
        return "unknown"
    items = list(probes)
    # R4c-a 复核④（8201321800）+第三头票（8201986072）/Mac 8201542924：
    # 确定 False **完整采集**先于数量/shape 归并——单探针 False 也
    # occupied，数量门仅用于 available
    for item in items:
        if isinstance(item, dict) and item.get("free") is False:
            return "occupied"
    if len(items) < 2:
        return "unknown"
    sources: list[str] = []
    read_failed = False
    for item in items:
        if not isinstance(item, dict):
            return "unknown"
        src = item.get("source")
        free = item.get("free")
        if not isinstance(src, str) or not src.strip():
            return "unknown"
        # R4c-a 复核③：strip 归一判重/存储——空白别名不得伪装异源
        #（casefold 归一并封大小写别名；注册名固定映射归 R4c-b）
        norm = src.strip().casefold()
        if norm in sources:
            return "unknown"          # 同源重复不构成异源
        sources.append(norm)
        if free is True:
            continue
        if free is False:
            continue                  # 已在遍 1 采集（不可达，守卫保留）
        read_failed = True            # free=None/缺失=读取失败
    if read_failed:
        return "unknown"
    return "available"


_IDENTITY_PROCESS_KEYS = frozenset(
    {"instance_id", "generation", "device_key", "port",
     "config_fingerprint"})
_IDENTITY_CONTAINER_KEYS = frozenset(
    {"container_id", "instance_id", "generation", "port", "device_id"})


def _identity_value_legal(key, value) -> bool:
    """identity 键值形状门（R4c-a 修复②）：非空/类型/域严格——None/空/
    bool/类型漂移一律非法。"""
    if value is None or isinstance(value, bool):
        return False
    if key in ("instance_id", "device_key"):
        return isinstance(value, str) and bool(value.strip())
    if key == "generation":
        return isinstance(value, int) and value > 0
    if key == "port":
        return isinstance(value, int) and 1 <= value <= 65535
    if key == "config_fingerprint":
        return (isinstance(value, str) and len(value) == 16
                and all(c in "0123456789abcdef" for c in value))
    if key == "container_id":
        return (isinstance(value, str) and len(value) == 64
                and all(c in "0123456789abcdef" for c in value))
    if key == "device_id":
        return isinstance(value, str) and bool(value.strip())
    return False


def reclaim_identity_verdict(expected, observed) -> str:
    """R4c-a identity 面白名单定形（§2/§3.3，修复②）：键集**恰为**进程
    五键（instance_id/generation/device_key/port/config_fingerprint）或
    容器五键（container_id/instance_id/generation/port/device_id）之一，
    逐键形状合法且类型严格相等（int vs float 漂移拒）才 match；unrelated
    相同键/全 None/缺键/未知键/跨形键集/形状非法→unknown（B 零写零信号）。
    observed 须为独立现核观测（由调用方注入；账面自证不构成 match）。"""
    if not isinstance(expected, dict) or not isinstance(observed, dict):
        return "unknown"
    keys = set(expected)
    if keys != set(observed):
        return "unknown"
    if keys == _IDENTITY_PROCESS_KEYS:
        pass
    elif keys == _IDENTITY_CONTAINER_KEYS:
        pass
    else:
        return "unknown"              # 键集不在白名单（unrelated 拒）
    for k in keys:
        if not _identity_value_legal(k, expected[k]) \
                or not _identity_value_legal(k, observed[k]):
            return "unknown"
        if type(expected[k]) is not type(observed[k]) \
                or expected[k] != observed[k]:
            return "unknown"
    return "match"


def reclaim_verdict(*, holder, resource, identity) -> dict:
    """回收判定完整定形（R4c-a §2，替换 R4a 放宽两参形）：三独立证据
    **同时成立**才 reclaimable——holder.exited（双核：PID+start_time）∧
    resource.clear（占用无含非受管 ∧ ≥2 独立探针可用）∧ identity.match
    （与待回收行完全一致）。任一 unknown → unknown 零写保留（阻断非删除
    队列）；resource 确定 False 先于 unknown；reasons 逐项列出未成立面
    （运营可见）。"""
    reasons: list[str] = []
    hv = holder.get("verdict") if isinstance(holder, dict) else None
    if hv == "exited":
        pass
    elif hv in ("alive", "unknown"):
        reasons.append(f"holder={hv}")
    else:
        reasons.append("holder=invalid")
    if not isinstance(resource, dict):
        reasons.append("resource=invalid")
    else:
        occ = resource.get("occupancy")
        avail = resource.get("available")
        if occ == "occupied":
            reasons.append("resource_occupancy=occupied")
        elif occ != "clear":
            reasons.append(f"resource_occupancy={occ!r}")
        if avail == "occupied":
            reasons.append("resource_available=occupied")
        elif avail != "available":
            reasons.append(f"resource_available={avail!r}")
    iv = identity.get("verdict") if isinstance(identity, dict) else None
    if iv != "match":
        reasons.append(f"identity={iv!r}")
    if reasons:
        return {"verdict": "unknown", "reasons": reasons}
    return {"verdict": "reclaimable", "reasons": []}


# ---------- R4c-b 回收完成核验纯面（⑤/⑥轮下沉：入口以原始读器自跑） ----------

def inspect_payload_verdict(data, *, cid, expect_instance, expect_generation,
                            host_port, container_port, device_value,
                            require_running: bool = True) -> int:
    """inspect json 载荷完整同代证据核（原 engines._inspect_payload_verify
    下沉：engines 预检与 reclaim_txn 完成入口共享单点）——Id/Running/Pid/
    实例代标签/DeviceRequests 绑定/HostPort 全量比对；失败 raise ValueError
    （消息带诊断）。require_running=False（not-running 面同核四元组身份，
    只免 Running 断言）。返回容器 pid。"""
    if not isinstance(data, dict):
        raise ValueError("inspect 根形状畸形（非对象）")
    for _f in ("State", "Config", "HostConfig", "NetworkSettings"):
        if not isinstance(data.get(_f), dict):
            raise ValueError(f"inspect 嵌套形状畸形（{_f} 非对象）")
    if data.get("Id") != cid:
        raise ValueError("inspect Id 与运行对象身份不一致")
    if require_running and not data.get("State", {}).get("Running"):
        raise ValueError("容器未处于 running")
    try:
        pid = int(data.get("State", {}).get("Pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    labels = data.get("Config", {}).get("Labels") or {}
    if container_verdict(
            cid, labels, host_port,
            expect_instance=expect_instance,
            expect_generation=expect_generation,
            expect_port=host_port) != "verified":
        raise ValueError("容器标签/端口与预留身份不一致")
    requests = data.get("HostConfig", {}).get("DeviceRequests") or []
    if not isinstance(requests, list) or any(
            not isinstance(r, dict) for r in requests):
        raise ValueError("inspect 嵌套形状畸形（DeviceRequests 条目）")
    for req in requests:
        ids = req.get("DeviceIDs")
        if not isinstance(ids, list) or any(
                not isinstance(d, str) or not d.strip() for d in ids):
            raise ValueError("inspect 嵌套形状畸形（DeviceIDs 形）")
    dev_ids = [d for req in requests for d in req["DeviceIDs"]]
    if len(dev_ids) != 1 or not _same_uuid(dev_ids[0], device_value):
        raise ValueError("DeviceRequests 与目标 UUID 非唯一对应")
    ports = data.get("NetworkSettings", {}).get("Ports")
    if not isinstance(ports, dict):
        raise ValueError("inspect 嵌套形状畸形（Ports 非对象）")
    port_key = f"{container_port}/tcp"
    binds = ports.get(port_key)
    if (binds is None or binds == []) and (
            not require_running and not data.get("State", {}).get("Running")):
        # 0.1.71 L03 实证：真实 Docker 停机后清空运行时 NetworkSettings.Ports，
        # 仅在 HostConfig.PortBindings 保留静态端口映射；运行中或 Ports 值畸形仍严拒
        host_bindings = data.get("HostConfig", {}).get("PortBindings")
        if not isinstance(host_bindings, dict):
            raise ValueError("inspect 嵌套形状畸形（PortBindings 非对象）")
        binds = host_bindings.get(port_key)
    if not isinstance(binds, list) or not binds:
        raise ValueError("inspect 嵌套形状畸形（目标端口绑定缺失/空）")
    host_ports = []
    for b in binds:
        if not isinstance(b, dict):
            raise ValueError("inspect 嵌套形状畸形（绑定项非对象）")
        hp = b.get("HostPort")
        if not isinstance(hp, str) or not hp.strip() \
                or not hp.strip().isdigit():
            raise ValueError("inspect 嵌套形状畸形（HostPort 无效）")
        host_ports.append(hp)
    if str(host_port) not in host_ports:
        raise ValueError("实际 HostPort 与声明端口不一致")
    return pid


def target_card_free(occ_rows, key: str) -> bool | None:
    """共享目标卡资源判定（原 engines._target_card_free 下沉；⑦轮
    8213581255③：核验责任在判据本身）——整个占用观测先校验：非 list/
    行非 dict/pid 非 int（bool 拒）/uuid 非空 str 且非 canonical →
    unknown（None，不当作他卡放行）；他卡合法行不阻断；本卡行阻断。"""
    target_uuid = key[len("gpu:"):] if key.startswith("gpu:") else ""
    if not target_uuid or not is_valid_device_uuid(target_uuid):
        return None
    if not isinstance(occ_rows, list):
        return None
    for r in occ_rows:
        if not isinstance(r, dict):
            return None
        pid_, u_ = r.get("pid"), r.get("uuid")
        if (isinstance(pid_, bool) or not isinstance(pid_, int)
                or not isinstance(u_, str) or not u_.strip()
                or not is_valid_device_uuid(u_)):
            return None
    return not any(_same_uuid(r.get("uuid"), target_uuid)
                   for r in occ_rows)


def darwin_budget_verdict(profile: dict | None,
                          requested_peak_bytes: int) -> dict:
    """M02 / R4c-c Darwin 统一内存发射预算闸（纯函数，fail-closed）。

    不重复扣除系统预留：effective_headroom = min(inference_budget_bytes,
    max(0, mem_total_bytes - mem_used_bytes))；画像缺失/非 ok、请求值非法、
    超推理净上限或当前系统内存压力致可用余量不足一律拒绝。"""
    if isinstance(requested_peak_bytes, bool) \
            or not isinstance(requested_peak_bytes, int) \
            or requested_peak_bytes <= 0:
        return {"allowed": False, "reason": "invalid_memory_budget",
                "requested_bytes": requested_peak_bytes}
    if not isinstance(profile, dict) or profile.get("state") != "ok":
        return {"allowed": False, "reason": "memory_probe_unknown",
                "requested_bytes": requested_peak_bytes}
    total = profile.get("mem_total_bytes")
    used = profile.get("mem_used_bytes")
    budget = profile.get("inference_budget_bytes")
    for val in (total, used, budget):
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            return {"allowed": False, "reason": "memory_probe_unknown",
                    "requested_bytes": requested_peak_bytes}
    if requested_peak_bytes > budget:
        return {
            "allowed": False,
            "reason": "exceeds_inference_budget",
            "requested_bytes": requested_peak_bytes,
            "inference_budget_bytes": budget,
            "mem_total_bytes": total,
            "mem_used_bytes": used,
        }
    free_headroom = max(0, total - used)
    effective_headroom = min(budget, free_headroom)
    if requested_peak_bytes > effective_headroom:
        return {
            "allowed": False,
            "reason": "memory_pressure_exceeds_headroom",
            "requested_bytes": requested_peak_bytes,
            "effective_headroom_bytes": effective_headroom,
            "inference_budget_bytes": budget,
            "mem_total_bytes": total,
            "mem_used_bytes": used,
        }
    return {
        "allowed": True,
        "reason": "within_budget",
        "requested_bytes": requested_peak_bytes,
        "effective_headroom_bytes": effective_headroom,
        "inference_budget_bytes": budget,
        "mem_total_bytes": total,
        "mem_used_bytes": used,
    }


def darwin_process_release_verdict(pid: int, *, pgid: int | None = None,
                                   runner=None) -> dict:
    """R4c-c Darwin 独立资源释放读器：footprint -p <pid> 与 ps pgid 清零双证。

    返回 {"released": True|False|None, "footprint_clear": bool|None,
    "pgid_clear": bool|None, "reason": str}。
    - footprint rc!=0 且输出明确含 "unable to find pid" / "no processes"（EX_NOINPUT=66）
      视为该实例图形/统一内存足迹已消散；rc==0 视为仍在持有（False）；工具缺失/超时/
      未知错误视为 None（unknown，绝不放行删租约）。
    - ps -A -o pid=,pgid= 核对目标 pgid（默认等于 pid，因 start_new_session=True）
      零存活子进程；残留即 False，工具异常即 None。"""
    if isinstance(pid, bool) or not isinstance(pid, int) or not (1 <= pid <= _PID_MAX):
        return {"released": None, "footprint_clear": None,
                "pgid_clear": None, "reason": "invalid_pid"}
    target_pgid = pid if pgid is None else pgid
    if isinstance(target_pgid, bool) or not isinstance(target_pgid, int) \
            or not (1 <= target_pgid <= _PID_MAX):
        return {"released": None, "footprint_clear": None,
                "pgid_clear": None, "reason": "invalid_pgid"}
    run = runner if runner is not None else subprocess.run
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"}

    # 1) footprint -p <pid>
    fp_clear: bool | None = None
    try:
        fp_proc = run(["footprint", "-p", str(pid)], capture_output=True,
                      text=True, timeout=5, env=env)
        fp_rc = getattr(fp_proc, "returncode", None)
        fp_err = ((getattr(fp_proc, "stderr", "") or "") + "\n"
                  + (getattr(fp_proc, "stdout", "") or "")).lower()
        if fp_rc == 0:
            fp_clear = False
        elif fp_rc == 66 or "unable to find pid" in fp_err \
                or "unable to find any processes" in fp_err:
            fp_clear = True
        else:
            fp_clear = None
    except (OSError, subprocess.SubprocessError):
        fp_clear = None

    # 2) ps -A -o pid=,pgid=
    pg_clear: bool | None = None
    try:
        ps_proc = run(["ps", "-A", "-o", "pid=,pgid="], capture_output=True,
                      text=True, timeout=5, env=env)
        if getattr(ps_proc, "returncode", 1) == 0:
            survivors = []
            for ln in (getattr(ps_proc, "stdout", "") or "").splitlines():
                parts = ln.split()
                if len(parts) < 2:
                    continue
                try:
                    p_i, g_i = int(parts[0]), int(parts[1])
                except ValueError:
                    continue
                if g_i == target_pgid:
                    survivors.append(p_i)
            pg_clear = len(survivors) == 0
        else:
            pg_clear = None
    except (OSError, subprocess.SubprocessError):
        pg_clear = None

    if fp_clear is None or pg_clear is None:
        return {"released": None, "footprint_clear": fp_clear,
                "pgid_clear": pg_clear, "reason": "darwin_release_probe_unknown"}
    if fp_clear and pg_clear:
        return {"released": True, "footprint_clear": True,
                "pgid_clear": True, "reason": "darwin_footprint_and_pgid_clear"}
    return {"released": False, "footprint_clear": fp_clear,
            "pgid_clear": pg_clear, "reason": "darwin_process_or_footprint_active"}
