# 块12 O6 S4：托盘状态轮询面——/api/status + /admin/pools/status → 三态映射。
#
# 三态（规划 §3.7）：运行中 = 网关状态 ok 且无池降级；池降级 = 网关 ok 但
# 任一池 fallback/降级；已停止 = 网关不可达。
# S4b-1（安全评审第十批）：状态读面零凭据——两读面 0.1.x 回环免认证，
# 不携带任何 Authorization（本地 key 不进请求头）；read_bearer_key 保留
# 为未来 admin 面专用凭据接入位。菜单/状态面永不展示密钥。
# 轮询间隔常量 5s + 失败退避（翻倍封顶 60s）。
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Callable

from . import config

# ---------- 三态常量（tray_linux 图标映射同源） ----------

STATE_RUNNING = "running"
STATE_DEGRADED = "degraded"
STATE_STOPPED = "stopped"

# REV-O6-2（Mac 方案评审）：401/403 ≠ 不可达——读面被门控（今日无门控为
# 潜伏态；读面门控落地或 key 轮换后即现形）→ auth-rejected 哨兵（常量串，
# 非异常对象——异常文本永不出境）。按「无法确认全绿即亮警示」既有原则
# 映射 degraded（网关 HTTP 层活着应答 401=非「已停止」）；其余 HTTP 错误
# 与连接不可达仍 None（=「已停止」证据）。
AUTH_REJECTED = "auth-rejected"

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

    gateway: /api/status 解析体（name=="atlasfabric" 才认）或 None=不可达
    或 AUTH_REJECTED=读面被门控（REV-O6-2）；pools: /admin/pools/status
    解析体或 None=不可得或 AUTH_REJECTED。
    门控哨兵 → 降级（无法确认全绿即亮警示，下一拍自愈）；网关 ok 但池面
    不可得 → 降级（保守同则）。"""
    if gateway == AUTH_REJECTED or pools == AUTH_REJECTED:
        return STATE_DEGRADED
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
    """凭据接入位（S4b-1 保留函数体，状态读面已不再调用）。

    security policy≠off 时读 keys.json 首个启用条目的 secrets 明文
    （config.key_value 同解析，服务端语义为准；不做过期复判）。
    policy=off / 无可用 key / 配置域损坏 → None。
    复用前须先验证目的地（安全评审第十批：若未来引入认证态读面，用
    专用 status-only 凭据并先验证目的地——本函数不直达数据面）。托盘
    零炸点：异常收敛为 None。"""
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


# ---------- 轮询取面（stdlib urllib，注入 opener 供测试） ----------
#
# S4b-2：生产 opener 专用构建——ProxyHandler({}) 禁环境代理（http_proxy/
# https_proxy/all_proxy 等：本地流量与任何凭据面绝不经代理出境）+
# 重定向一律拒绝（只认回环直答，跟跳可能离域/被导流）。
READ_BUDGET_BYTES = 1 << 20   # S4b-3：响应体字节预算（超限=截断失败不解析）
READ_CHUNK_BYTES = 65536


class _RefuseRedirectHandler(urllib.request.HTTPRedirectHandler):
    """3xx 一律不跟跳：redirect_request 返回 None → 交默认错误处理器
    抛 HTTPError → 上层按不可达处置。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def prod_opener() -> urllib.request.OpenerDirector:
    """生产 opener 工厂（每次新建，测试可断言 handler 形态；运行面用单例）。"""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _RefuseRedirectHandler())


_PROD_OPENER = prod_opener()


def _fetch_json(url: str, *, opener=None, timeout: float = FETCH_TIMEOUT_S):
    req = urllib.request.Request(url)  # S4b-1：状态读面零凭据，不加 Authorization
    opener = opener if opener is not None else _PROD_OPENER
    # 注入面=裸 callable(req, timeout)；生产面=OpenerDirector（.open 语义）
    open_fn = opener.open if hasattr(opener, "open") else opener
    try:
        with open_fn(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            # S4b-3：deadline 覆盖连接+头（socket timeout，逐操作有界）+体
            #（分块读累计计时——逐块超时叠加无法绕过总预算）；字节预算
            # 兜底永 EOF/超大响应，截断即失败不解析。取舍：分块+monotonic
            # 比「单次 read(预算)」多 ~10 行，换取滴流响应体也有总时长上界。
            chunks: list[bytes] = []
            total = 0
            deadline = time.monotonic() + timeout
            while True:
                if total >= READ_BUDGET_BYTES:
                    return None
                if time.monotonic() > deadline:
                    return None
                # Q11（0.1.46 #6 收口）：read1 逐「可用块」返回——read(n) 在
                # chunked 流上会跨 chunk 累积阻塞至 n/EOF，deadline 判据只在
                # read 返回间执行，滴流体可膨胀单次 read 窗口（真回环慢体
                # 实证 0.5s 超时下墙钟 1.6s+，无限滴流不可界）。read1 每次至
                # 多阻塞一个 sock timeout，总预算真实钳住。无 read1 的
                # 注入面（mock 文件对象）回退 read（语义兼容）。
                read1 = getattr(resp, "read1", None)
                if read1 is not None:
                    chunk = read1(min(READ_CHUNK_BYTES,
                                      READ_BUDGET_BYTES - total))
                else:
                    chunk = resp.read(min(READ_CHUNK_BYTES,
                                          READ_BUDGET_BYTES - total))
                if not chunk:
                    break
                total += len(chunk)
                chunks.append(chunk)
                if time.monotonic() > deadline:
                    return None
            return json.loads(b"".join(chunks).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # REV-O6-2：401/403 单独分型（读面被门控≠服务不可达）→ 哨兵；
        # 其余 HTTP 错误码照旧 None。code 为 int，无异常文本外泄面。
        if exc.code in (401, 403):
            return AUTH_REJECTED
        return None
    except (OSError, ValueError):
        # URLError/socket 超时（⊂OSError）与 JSON 解析失败——
        # 一律 None（不可达态），异常文本不外泄（脱敏：可能夹带请求面信息）
        return None


def poll_gateway(base_url: str, *, opener=None,
                 timeout: float = FETCH_TIMEOUT_S):
    """/api/status → 解析体；不可达/非本产品响应 → None（=「已停止」证据）；
    读面被门控（401/403）→ AUTH_REJECTED 哨兵（REV-O6-2）。"""
    data = _fetch_json(f"{base_url}/api/status", opener=opener,
                       timeout=timeout)
    if data == AUTH_REJECTED:
        return AUTH_REJECTED
    if isinstance(data, dict) and data.get("name") == "atlasfabric":
        return data
    return None


def poll_pools(base_url: str, *, opener=None,
               timeout: float = FETCH_TIMEOUT_S):
    """/admin/pools/status → 解析体；不可达/形态不符 → None；
    读面被门控（401/403）→ AUTH_REJECTED 哨兵（REV-O6-2）。"""
    data = _fetch_json(f"{base_url}/admin/pools/status",
                       opener=opener, timeout=timeout)
    if data == AUTH_REJECTED:
        return AUTH_REJECTED
    if isinstance(data, dict) and isinstance(data.get("pools"), dict):
        return data
    return None


def make_state_poller(root: Path, port: int,
                      opener=None) -> Callable[[], str]:
    """托盘状态器组装：回环读面轮询 → 三态字面量。
    S4b-1：状态读面零凭据（两读面 0.1.x 回环免认证）；root 预留为
    admin 面专用凭据接入位（启用前先验证目的地，见 read_bearer_key）。
    零炸点：任何获取/解析异常（含 opener 奇异形态）→「已停止」，异常对象
    与其文本（可能夹带请求面信息）绝不出境。"""
    base_url = f"http://127.0.0.1:{int(port)}"

    def poll() -> str:
        try:
            gateway = poll_gateway(base_url, opener=opener)
            pools = poll_pools(base_url, opener=opener)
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
