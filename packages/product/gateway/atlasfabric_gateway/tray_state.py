# 块12 O6 S4：托盘状态轮询面——/api/status + /admin/pools/status → 三态映射。
#
# 三态（规划 §3.7）：运行中 = 网关状态 ok 且无池降级；池降级 = 网关 ok 但
# 任一池 fallback/降级；已停止 = 网关不可达。
# R-O6-4：auth≠off 时从数据根本地读 key 携带（既有 secrets 域，同信任域；
# 菜单/状态面永不展示密钥）；轮询间隔常量 5s + 失败退避（翻倍封顶 60s）。
from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Callable

from . import config

# ---------- 三态常量（tray_linux 图标映射同源） ----------

STATE_RUNNING = "running"
STATE_DEGRADED = "degraded"
STATE_STOPPED = "stopped"

# ---------- 轮询节拍 ----------

POLL_INTERVAL_S = 5       # 轮询间隔常量（规划钉值）
POLL_BACKOFF_CAP_S = 60   # 连续失败退避封顶
FETCH_TIMEOUT_S = 2.0     # 回环读面超时（有界，托盘不得悬挂）

# ---------- 降级信号分类（pools.py reason/error 词表同名义） ----------
#
# 瞬态回退位形：主选目标不可用，池正吃备用（= 规划「fallback」）
_DEGRADED_REASONS = frozenset({"cooldown", "local_not_ready"})
# 池当前无可用落点（该协议不可服务；fallback_disabled = 主选失败且回退被关）
_DEGRADED_ERRORS = frozenset({"no_ready_target", "fallback_disabled",
                              "no_compatible_target"})
# 配置形状（审慎不计降级）：pool_disabled（刻意停用）、location_not_allowed、
# no_evidence、cloud_model_missing、profile_model_missing、
# cross_location_disabled——静态配置态，非运行期退化，不点亮托盘警示。


def pool_degraded(entry) -> bool:
    """单池降级判定（/admin/pools/status 池条目；畸形条目=无证据不判降）。"""
    if not isinstance(entry, dict):
        return False
    for proto in ("openai", "anthropic"):
        sel = entry.get(proto)
        if not isinstance(sel, dict):
            continue
        if sel.get("error") in _DEGRADED_ERRORS:
            return True
        for decision in sel.get("decisions") or []:
            if (isinstance(decision, dict)
                    and decision.get("reason") in _DEGRADED_REASONS):
                return True
    return False


def map_state(gateway, pools) -> str:
    """三态判定纯函数（RED 主战场，表驱动钉死）。

    gateway: /api/status 解析体（name=="atlasfabric" 才认）或 None=不可达；
    pools: /admin/pools/status 解析体或 None=不可得。
    网关 ok 但池面不可得 → 降级（保守：无法确认全绿即亮警示，下一拍自愈）。"""
    if not isinstance(gateway, dict) or gateway.get("name") != "atlasfabric":
        return STATE_STOPPED
    pools_map = pools.get("pools") if isinstance(pools, dict) else None
    if not isinstance(pools_map, dict):
        return STATE_DEGRADED
    for entry in pools_map.values():
        if pool_degraded(entry):
            return STATE_DEGRADED
    return STATE_RUNNING


# ---------- 凭据面（R-O6-4：同信任域本地读，只携不显） ----------

def read_bearer_key(root: Path) -> str | None:
    """托盘轮询凭据：security policy≠off 时读 keys.json 首个启用条目的
    secrets 明文（config.key_value 同解析，服务端语义为准；不做过期复判）。
    policy=off / 无可用 key / 配置域损坏 → None（读面 0.1.x 本就不门控，
    携带仅为受限遥测面降级沿 O4/O5 语义）。托盘零炸点：异常收敛为 None。"""
    try:
        policy = (config.read_security(root)["security"] or {}).get("policy")
        if policy == "off":
            return None
        for entry in config.read_keys(root).get("keys", []):
            if not isinstance(entry, dict) or entry.get("enabled") is False:
                continue
            value = config.key_value(root, entry)
            if value:
                return value
    except (config.ConfigError, OSError):
        return None
    return None


# ---------- 轮询取面（stdlib urllib，注入 opener 供测试/代理面） ----------

def _fetch_json(url: str, *, key: str | None = None, opener=None,
                timeout: float = FETCH_TIMEOUT_S):
    req = urllib.request.Request(url)
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    opener = opener if opener is not None else urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        # URLError/HTTPError/socket 超时（⊂OSError）与 JSON 解析失败——
        # 一律 None（不可达态），异常文本不外泄（脱敏：可能夹带请求面信息）
        return None


def poll_gateway(base_url: str, *, key: str | None = None, opener=None,
                 timeout: float = FETCH_TIMEOUT_S):
    """/api/status → 解析体；不可达/非本产品响应 → None（=「已停止」证据）。"""
    data = _fetch_json(f"{base_url}/api/status", key=key, opener=opener,
                       timeout=timeout)
    if isinstance(data, dict) and data.get("name") == "atlasfabric":
        return data
    return None


def poll_pools(base_url: str, *, key: str | None = None, opener=None,
               timeout: float = FETCH_TIMEOUT_S):
    """/admin/pools/status → 解析体；不可达/形态不符 → None。"""
    data = _fetch_json(f"{base_url}/admin/pools/status", key=key,
                       opener=opener, timeout=timeout)
    if isinstance(data, dict) and isinstance(data.get("pools"), dict):
        return data
    return None


def make_state_poller(root: Path, port: int,
                      opener=None) -> Callable[[], str]:
    """托盘状态器组装：读面轮询 + 本地凭据携带 → 三态字面量。
    零炸点：任何获取/解析异常（含 opener 奇异形态）→「已停止」，异常对象
    与其文本（可能夹带请求面信息）绝不出境。"""
    base_url = f"http://127.0.0.1:{int(port)}"

    def poll() -> str:
        try:
            key = read_bearer_key(root)
            gateway = poll_gateway(base_url, key=key, opener=opener)
            pools = poll_pools(base_url, key=key, opener=opener)
        except Exception:  # noqa: BLE001 — 托盘状态面零炸点（见 docstring）
            return STATE_STOPPED
        return map_state(gateway, pools)

    return poll


class PollScheduler:
    """轮询节拍：成功回基值；连续失败翻倍封顶（5→10→20→40→60→60…）。
    规划钉值：基值 5s、封顶 60s（POLL_INTERVAL_S / POLL_BACKOFF_CAP_S）。"""

    def __init__(self, interval_s: float = POLL_INTERVAL_S,
                 cap_s: float = POLL_BACKOFF_CAP_S):
        if interval_s <= 0:
            raise ValueError("interval_s 必须 > 0")
        if cap_s < interval_s:
            raise ValueError("cap_s 不得小于 interval_s")
        self.interval_s = float(interval_s)
        self.cap_s = float(cap_s)
        self._next = float(interval_s)

    @property
    def current(self) -> float:
        return self._next

    def next_interval(self, ok: bool) -> float:
        """ok=True 回基值；False 翻倍封顶。返回本拍后的下一次间隔。"""
        if ok:
            self._next = self.interval_s
        else:
            self._next = min(self._next * 2, self.cap_s)
        return self._next
