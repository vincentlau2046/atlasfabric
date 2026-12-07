# 上游健康周期探测（0.1.9 C）：TCP 探活（云/本地同规则），独立线程，
# 绝不阻塞转发路径与启动；失败指数退避（2^n × interval，封顶 16×）。
# 状态语义（plan §C）：ok/down = 探测结果；unbound/disabled = 配置派生（不探测）。
# 未探测的启用上游如实呈现 down（fail-closed），启动即发的首个探测拍数秒内纠正。
from __future__ import annotations

import socket
import threading
import time
import urllib.parse
from pathlib import Path

from . import config


def probe_tcp(base_url: str, timeout: float = 3.0) -> bool:
    """TCP 探活：连接成功即活。云/本地同规则；不带鉴权、不做协议假设——
    健康徽标回答的是「本机可达性」（串机死端点问题面），不是 API 语义正确性。"""
    try:
        u = urllib.parse.urlsplit(base_url)
        host = u.hostname
        if not host:
            return False
        port = u.port
        if port is None:
            port = 443 if u.scheme == "https" else 80
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


class UpstreamHealthMonitor:
    """逐上游健康态缓存 + 周期探测线程。

    - snapshot()：全部 profile 的 {id, state, last_checked}——unbound/disabled
      配置派生；启用且有 binding 者取探测结果（未探测呈现 down）。
    - probe_once()：只探「到期」的启用+绑定上游（线程拍调用；测试可手动驱动）。
    - 退避：连续失败 delay = min(interval × 2^fails, 16×interval)；成功归零。
      死端点（连接拒绝）即时收敛，超时类收敛于 timeout；退避只为不持续打扰。
    - clock/prober 可注入（测试确定性）；配置损坏吞掉不炸线程（损坏态由
      装载与 HTTP 面如实报错，与既有语义一致）。
    """

    def __init__(self, root: Path, interval_s: int = 60, timeout_s: float = 3.0,
                 clock=time.monotonic, prober=None):
        self.root = Path(root)
        self.interval_s = interval_s
        self.timeout_s = timeout_s
        self._clock = clock
        self._prober = prober if prober is not None else probe_tcp
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}  # pid → {state, fails, next_due, last_checked}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> list[dict]:
        profs = config.read_profiles(self.root)["profiles"]
        bnds = config.read_bindings(self.root)["bindings"]
        rows = []
        with self._lock:
            for pid, prof in profs.items():
                if prof.get("enabled") is not True:
                    state, checked = "disabled", None
                else:
                    bnd = bnds.get(pid)
                    base = bnd.get("openai_base_url") if isinstance(bnd, dict) else None
                    if not (isinstance(base, str) and base):
                        state, checked = "unbound", None
                    else:
                        st = self._state.get(pid)
                        state = st["state"] if st else "down"
                        checked = st.get("last_checked") if st else None
                rows.append({"id": pid, "state": state, "last_checked": checked})
        return rows

    def probe_once(self) -> None:
        try:
            effective = config.read_effective_upstreams(self.root)["upstreams"]
        except config.ConfigError:
            return  # 配置损坏不炸探测线程
        now = self._clock()
        with self._lock:
            due = {pid: e["openai_base_url"] for pid, e in effective.items()
                   if pid not in self._state or self._state[pid]["next_due"] <= now}
        for pid, base in due.items():
            ok = self._prober(base, self.timeout_s)
            with self._lock:
                prev = self._state.get(pid, {})
                if ok:
                    self._state[pid] = {"state": "ok", "fails": 0,
                                        "next_due": now + self.interval_s,
                                        "last_checked": config.now_iso()}
                else:
                    fails = prev.get("fails", 0) + 1
                    delay = min(self.interval_s * (2 ** min(fails, 4)),
                                self.interval_s * 16)
                    self._state[pid] = {"state": "down", "fails": fails,
                                        "next_due": now + delay,
                                        "last_checked": config.now_iso()}
        with self._lock:  # 摘除已不在路由视图的陈旧探测态
            for pid in list(self._state):
                if pid not in effective:
                    del self._state[pid]

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="upstream-health")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self.probe_once()
            except Exception:  # noqa: BLE001 — 探测线程绝不带崩网关
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
