# 宿主双硬件画像（块9 O3 S1，D7①）：NvidiaCudaAdapter（Linux，nvidia-smi）+
# AppleSiliconAdapter（darwin-arm64，sysctl/vm_stat 统一内存）。
# 红线（ledger §一）：device.py 只读采集零写状态；工具缺失/解析失败一律降级
# {"source": ..., "state": "unknown"}，绝不向调用方抛异常（画像观测面失败不得
# 拖垮 /api/gpu）。子进程调用经可注入 runner（缺省 subprocess.run），测试注入
# 合成 fixture，不夹带真实环境值；平台判定参数化（applies / host_profile 入参），
# Linux 单测可跑全部代码路径。
from __future__ import annotations

import platform as _platform_mod
import subprocess
import sys

# darwin 统一内存系统预留（AppleSiliconAdapter）：推理可用预算 = 总量 − 预留。
# 集中为模块常量，精调归 M1（Mac 真机窗口）；不散落调用点。
DARWIN_MEM_RESERVE_BYTES = 8 * 1024 ** 3

# 画像采集子进程预算（nvidia-smi / sysctl / vm_stat 共用；/api/gpu 为全预算
# 实时读，非逐请求热路径）。
_TOOL_TIMEOUT_S = 5.0


def _degraded(source: str) -> dict:
    """降级画像形：source 如实、state=unknown、无数值（不伪造）。"""
    return {"source": source, "state": "unknown"}


class NvidiaCudaAdapter:
    """Linux 宿主 NVIDIA 画像：nvidia-smi 双查（GPU 概览 + 占卡进程）。"""

    source = "nvidia-smi"

    def __init__(self, runner=subprocess.run):
        self._runner = runner

    @staticmethod
    def applies(platform: str, machine: str) -> bool:
        # /api/gpu 并入映射（ledger §二 S1）：Linux→Nvidia 适配器。目标形态
        # linux-x64（vince-pc 与 L1 现场）；其余 Linux 形态同样尝试采集，
        # nvidia-smi 缺失自然降级 unknown（不做平台硬折）。
        return platform.startswith("linux")

    def profile(self) -> dict:
        try:
            gpus = self._query_gpus()
            holders = self._query_card_holders()
        except Exception:  # 画像面契约：采集/解析任何失败都降级，绝不外抛
            return _degraded(self.source)
        return {"source": self.source, "state": "ok",
                "gpus": gpus,
                "external_hint": len(holders) > 0}

    def _query_gpus(self) -> list[dict]:
        out = self._run(["nvidia-smi",
                         "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                         "--format=csv,noheader,nounits"])
        gpus = []
        for line in out.strip().splitlines():
            name, used, total, util = [c.strip() for c in line.split(",")]
            gpus.append({"name": name, "used_mb": int(used),
                         "total_mb": int(total), "util_pct": int(util)})
        if not gpus:
            raise ValueError("nvidia-smi 无 GPU 行")  # 旧画像 state 语义保留
        return gpus

    def _query_card_holders(self) -> list[str]:
        out = self._run(["nvidia-smi", "--query-compute-apps=pid",
                         "--format=csv,noheader,nounits"])
        return [ln for ln in (l.strip() for l in out.splitlines()) if ln]

    def _run(self, argv: list[str]) -> str:
        # 空输出不在此判失败：占卡进程查询空 = 零进程（合法）；
        # GPU 概览的空/无行由 _query_gpus 上抛 ValueError 走降级。
        proc = self._runner(argv, capture_output=True, text=True,
                            timeout=_TOOL_TIMEOUT_S)
        if proc.returncode != 0:
            raise ValueError(f"nvidia-smi 退出码 {proc.returncode}")
        return proc.stdout


class AppleSiliconAdapter:
    """darwin-arm64 宿主画像：sysctl 芯片型号 + 统一内存总量，vm_stat 已用压力；
    可用预算 = 总量 − DARWIN_MEM_RESERVE_BYTES（预留常量，精调归 M1）。"""

    source = "sysctl+vm_stat"

    def __init__(self, runner=subprocess.run):
        self._runner = runner

    @staticmethod
    def applies(platform: str, machine: str) -> bool:
        return platform == "darwin" and machine == "arm64"

    def profile(self) -> dict:
        try:
            chip = self._sysctl("machdep.cpu.brand_string")
            total = int(self._sysctl("hw.memsize"))
            used = self._vm_stat_used()
        except Exception:  # 画像面契约：采集/解析任何失败都降级，绝不外抛
            return _degraded(self.source)
        return {"source": self.source, "state": "ok",
                "chip": chip,
                "mem_total_bytes": total,
                "mem_used_bytes": used,
                "inference_budget_bytes": max(0, total - DARWIN_MEM_RESERVE_BYTES)}

    def _sysctl(self, name: str) -> str:
        out = self._run(["sysctl", "-n", name])
        value = out.strip()
        if not value:
            raise ValueError(f"sysctl {name} 空输出")
        return value

    def _vm_stat_used(self) -> int:
        """已用压力 = (active + wired down + compressed) × 页大小。
        inactive/speculative 不计（可回收，非推理可用口径的扣减项）。"""
        text = self._run(["vm_stat"])
        page_size = None
        pages: dict[str, int] = {}
        for line in text.splitlines():
            if page_size is None and "Mach Virtual Memory Statistics" in line:
                # 形如「Mach Virtual Memory Statistics: (page size of 16384 bytes)」
                page_size = int(line.split("page size of ")[1].split(" ")[0])
                continue
            key, sep, val = line.partition(":")
            if sep and key.strip().startswith("Pages"):
                pages[key.strip()] = int(val.strip().rstrip("."))
        if page_size is None:
            raise ValueError("vm_stat 页大小缺失")
        used_pages = (pages.get("Pages active", 0)
                      + pages.get("Pages wired down", 0)
                      + pages.get("Pages compressed", 0))
        return used_pages * page_size

    def _run(self, argv: list[str]) -> str:
        proc = self._runner(argv, capture_output=True, text=True,
                            timeout=_TOOL_TIMEOUT_S)
        if proc.returncode != 0:
            raise ValueError(f"{argv[0]} 退出码 {proc.returncode}")
        return proc.stdout


_ADAPTERS = (NvidiaCudaAdapter, AppleSiliconAdapter)


def host_facts(platform: str | None = None, machine: str | None = None,
               runner=None) -> dict:
    """宿主事实统一投影（本地推理 P1，K02 单一事实源）：一次画像查询派生
    GPU 在场与理由、统一内存预算——部署建议（deploy_options）、安装预检与
    工作台消费同一份，消除各自独立探测的重复与不一致。profile 即
    host_profile() 原形（旧 API 字段保留）；本函数同样不外抛。"""
    # 分类在原 Linux 采集点保存（汇总票①+F4 追补）：wrapper 原位记录
    # **概览查询**（--query-gpu）的结果——不追加二次 -L，失败路径恰一次
    # 探测；外层旧画像 state 语义保持（空清单仍走 degraded），分类留内部
    # 事实层；holders 查询结果不参与分类（有卡后 holders 失败不得误判
    # no_tool）。Darwin 永不调 nvidia-smi → 失败恒 unknown。
    overview = {"seen": False, "missing": False, "rc": None,
                "lines": 0, "records": 0}
    real_runner = runner or subprocess.run

    def classifying_runner(argv, capture_output=True, text=True, timeout=None):
        is_overview = bool(argv) and argv[0] == "nvidia-smi" \
            and any("--query-gpu" in a for a in argv)
        try:
            proc = real_runner(argv, capture_output=capture_output,
                               text=text, timeout=timeout)
            if is_overview:
                overview["seen"] = True
                overview["rc"] = getattr(proc, "returncode", None)
                # 解析成功的 GPU 记录数（增量票 8176462286①）：CSV 4 字段
                # 数值纪律（镜像 _query_gpus 解析）——畸形非空文本 0 记录，
                # 不因原始行数误判 present
                lines = 0
                records = 0
                for ln in (getattr(proc, "stdout", "") or "").splitlines():
                    if not ln.strip():
                        continue
                    lines += 1
                    parts = [c.strip() for c in ln.split(",")]
                    if len(parts) < 4:
                        continue
                    try:
                        int(parts[1]), int(parts[2]), int(parts[3])
                    except ValueError:
                        continue
                    records += 1
                overview["lines"] = lines
                overview["records"] = records
            return proc
        except FileNotFoundError:
            if is_overview:
                overview["seen"] = True
                overview["missing"] = True
            raise

    profile = host_profile(platform, machine, classifying_runner)
    state = profile.get("state")
    gpus = profile.get("gpus") if isinstance(profile.get("gpus"), list) else []
    has_gpus_profile = state == "ok" and bool(gpus)
    if has_gpus_profile:
        gpu_signal = "present"
        gpu_reason = (f"检测到 NVIDIA GPU（{len(gpus)} 卡，"
                      f"画像 source={profile.get('source')}）")
    elif state == "ok":
        gpu_signal = "none"
        gpu_reason = "NVIDIA 工具正常、未列出 GPU（不用于资源分配）"
    elif overview["missing"]:
        # 工具缺失（含 PATH 不含）→ no_tool→下游 "none"→CPU-only 包基线
        # 放行——**包选择信号，不证明物理无卡，禁止用于资源分配/回收**；
        # **探测失败**才 "unknown"（拒绝分配/409 面）——两者不得塌缩。
        gpu_signal = "no_tool"
        gpu_reason = ("nvidia-smi 缺失——按无 NVIDIA 工具链处理"
                      "（不证明物理无卡；不用于资源分配）")
    elif (overview["seen"] and overview["rc"] == 0
          and overview["lines"] == 0):
        # 概览成功+空输出（外层 degraded 但内部事实=确定性无卡）→ none；
        # 不得作为资源回收依据（Task 3 硬约束）
        gpu_signal = "none"
        gpu_reason = "NVIDIA 工具正常、未列出 GPU（不用于资源分配）"
    elif (overview["seen"] and overview["rc"] == 0
          and overview["records"] > 0):
        # 概览成功且解析出 GPU 记录 → present——外层 degraded（holders
        # 失败）只丢占用细节不丢平台事实（增量票②：在场与占用未知分离），
        # 绝不误判 no_tool 放行 CPU
        gpu_signal = "present"
        gpu_reason = (f"检测到 NVIDIA GPU（概览解析 {overview['records']} 条"
                      "记录，画像降级不改变事实层结论；占用未知归租约面）")
    elif overview["seen"] and overview["rc"] == 0:
        # 概览成功但输出不可解析（畸形非空文本，增量票①）→ unknown
        # ——不得因原始行数误判 present，也不得算确定性无卡
        gpu_signal = "unknown"
        gpu_reason = "NVIDIA 概览输出不可解析——探测失败（GPU 在场未知）"
    else:
        gpu_signal = "unknown"
        gpu_reason = (f"宿主画像不可用（state={state}）——GPU 在场未知，"
                      "按未检测到处理")
    # 补充票③②（8197775877）：gpu_present 由最终 gpu_signal 派生——布尔
    # 一致（degraded+概览 present 时不得「有卡=无卡」；signal 为唯一事实层）
    return {"profile": profile, "gpu_present": gpu_signal == "present",
            "gpu_signal": gpu_signal, "gpu_reason": gpu_reason}


def host_profile(platform: str | None = None, machine: str | None = None,
                 runner=None) -> dict:
    """宿主双硬件画像入口（/api/gpu 并入，ledger §二 S1）：
    Linux→NvidiaCudaAdapter、darwin-arm64→AppleSiliconAdapter、其余 unknown。
    platform/machine 可注入（单测参数化跑全部代码路径）；runner 透传适配器
    （合成 fixture）。本函数同样不抛异常。"""
    plat = sys.platform if platform is None else platform
    mach = _platform_mod.machine() if machine is None else machine
    try:
        for adapter_cls in _ADAPTERS:
            if adapter_cls.applies(plat, mach):
                return adapter_cls(runner=runner or subprocess.run).profile()
    except Exception:  # 分派面兜底：契约是不外抛
        return _degraded("host")
    return {"source": "host", "state": "unknown"}
