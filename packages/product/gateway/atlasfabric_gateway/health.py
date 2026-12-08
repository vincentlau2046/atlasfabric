# 上游健康周期探测（0.1.9 C）：TCP 探活（云/本地同规则），独立线程，
# 绝不阻塞转发路径与启动；失败指数退避（2^n × interval，封顶 16×）。
# 状态语义（块1 T5 三态区分）：ok=已验证 / down=已探测失败 / pending=待探测
# （启用+绑定未测，不冒充已测失败）；unbound/disabled = 配置派生（不探测）。
# clock/prober 可注入（假时钟验节拍、合成探针），interval_s 构造时读一次
# （暂不支持热改——/api/status health_probe 回执明示需重启监视器）。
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
      配置派生；启用且有 binding 者取探测结果。块1 T5 三态区分（审计 health
      行：「down 且无检查时间不等于已测失败」）：pending=待探测（未测），
      down=已探测失败，ok=已验证；未探测不再冒充已测失败。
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
                        if st is None:
                            # 块1 T5：未测 = 待探测（pending），不冒充已测失败
                            state, checked = "pending", None
                        elif st.get("base") != base:
                            # 评审 #6：结果归属被探端点——binding 换端点后旧结果
                            # 不得记在新端点头上（unverified → pending，待重探）
                            state, checked = "pending", None
                        else:
                            state, checked = st["state"], st.get("last_checked")
                rows.append({"id": pid, "state": state, "last_checked": checked})
        return rows

    def _probe_bounded(self, base):
        """单探墙钟上限：socket timeout 不约束 getaddrinfo 与多地址尝试
        （无解析级超时参数）——工作线程 + join 上限，超时即判 down；迟到结果
        只留在弃线程内不发布，一个慢端点不拖住整个探测拍。"""
        holder = {}

        def work():
            try:
                holder["ok"] = self._prober(base, self.timeout_s)
            except Exception:  # noqa: BLE001 — 单探异常即 down
                holder["ok"] = False

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(self.timeout_s + 2.0)  # 解析+多地址尝试的墙钟上限
        if t.is_alive():
            return False  # 弃线程的迟到结果永不发布
        return holder.get("ok", False)

    def probe_once(self) -> None:
        try:
            effective = config.read_effective_upstreams(self.root)["upstreams"]
        except config.ConfigError:
            return  # 配置损坏不炸探测线程
        now = self._clock()
        with self._lock:
            due = {}
            for pid, e in effective.items():
                base = e["openai_base_url"]
                st = self._state.get(pid)
                # binding 变更即刻到期（不等退避/间隔）；正常到期按 next_due
                if st is None or st.get("base") != base or st["next_due"] <= now:
                    due[pid] = base
        if due:
            # 终审 I14：到期条目并行探测（每条仍走 _probe_bounded 墙钟上限）。
            # 串行时 N 个死端点要 N×(timeout+2) 才出一拍，慢拍拖住快照与监测
            # 节拍；并行后一拍墙钟 ≈ 最慢单探，互不拖住。
            results: dict = {}
            workers = []
            for pid, base in due.items():
                def work(pid=pid, base=base):
                    results[pid] = self._probe_bounded(base)
                t = threading.Thread(target=work, daemon=True)
                workers.append(t)
                t.start()
            for t in workers:
                t.join(self.timeout_s + 3.0)  # 收尾等待；_probe_bounded 已封顶
        for pid, base in due.items():
            ok = results.get(pid, False)  # 迟到弃探按 down（fail-closed 不变）
            with self._lock:
                prev = self._state.get(pid, {})
                if ok:
                    self._state[pid] = {"state": "ok", "fails": 0, "base": base,
                                        "next_due": now + self.interval_s,
                                        "last_checked": config.now_iso()}
                else:
                    fails = prev.get("fails", 0) + 1
                    delay = min(self.interval_s * (2 ** min(fails, 4)),
                                self.interval_s * 16)
                    self._state[pid] = {"state": "down", "fails": fails, "base": base,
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
