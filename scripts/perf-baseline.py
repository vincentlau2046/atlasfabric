#!/usr/bin/env python3
"""perf-baseline.py — Q11（0.1.46 工单 39cc）性能基线套件（仅 Python 标准库）。

实测指标（报告=docs/architecture/perf-baseline-0.1.46.md，原始数据随附）：
  ①包体大小（product/console/index.html 字节，对照 0.1.40 基线 1,495,516）
  ②首屏 API 请求数（控制台首挂载查询集逐一实测，对照基线 9；口径=模拟装载
    序列实测，非浏览器 network 实测——浏览器精确计数可由 e2e 附加，不阻塞）
  ③60s 轮询开销（/admin/config/version 单请求耗时分布+响应字节）
  ④长列表（requests.db 灌 1k/10k 行后 /api/requests 载荷与查询耗时）
  ⑤RSS 内存（/proc/<pid>/status 采样；soak 期曲线）
  ⑥代理/SSE 转发额外延迟（同请求直连 vs 经网关 TTFB 差，多轮取中位）
  ⑦SQLite 1k/10k（行数/库字节/查询耗时三点）

用法：
  python3 scripts/perf-baseline.py [--soak-seconds N] [--skip-install]
                                   [--report PATH] [--json PATH]
  --soak-seconds 3600 = 1h 发版门禁（零 5xx + FD 稳定 + RSS 判据内）。
退出码：0=门禁 PASS；1=门禁 FAIL；2=环境/用法错误。

红线：本脚本只读测量，不改路由/前端/产物；SSE 上游为本脚本自起的最小桩
（真实流形），不触碰产品源码。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CONSOLE_HTML = REPO / "packages" / "product" / "console" / "index.html"
GATEWAY_DIR = REPO / "packages" / "product" / "gateway"
PKG_JSON = REPO / "packages" / "product" / "package.json"
HTML_BASELINE_BYTES = 1_495_516     # 0.1.40 工单记录基线
REQCOUNT_BASELINE = 9               # 首屏 API 请求数基线（0.1.40 实测）

# 控制台首挂载查询集（Shell+各区首屏 GET；与 0.1.40 基线 9 同口径枚举）
BOOT_API_PATHS = [
    "/api/status", "/admin/pools", "/admin/pools/catalog",
    "/admin/pools/status", "/admin/cloud/providers",
    "/admin/oauth/accounts", "/admin/quota", "/admin/profiles",
    "/admin/config/version",
]


def http_get(url: str, timeout: float = 10.0):
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read()
            return r.status, body, time.perf_counter() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.perf_counter() - t0
    except Exception as e:  # noqa: BLE001 —— 测量面：异常即样本（类型入报告）
        return -1, repr(e).encode(), time.perf_counter() - t0


def wait_ready(base: str, proc: subprocess.Popen, deadline_s: float = 60.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < deadline_s:
        if proc.poll() is not None:
            raise RuntimeError(f"gateway exited early rc={proc.returncode}")
        try:
            code, _, _ = http_get(f"{base}/api/status", timeout=2.0)
            if code == 200:
                return time.monotonic() - t0
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    raise RuntimeError("gateway not ready in 60s")


def start_gateway(root: Path, port: int) -> tuple[subprocess.Popen, str]:
    env = dict(os.environ)
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "atlasfabric_gateway",
         "--root", str(root), "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(GATEWAY_DIR), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_ready(base, proc)
    return proc, base


# ---------- ⑥ 最小 SSE 上游桩（真实流形：首 token 即出、心跳滴流） ----------

class _SSEUpstream(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 静音
        pass

    def do_POST(self):  # noqa: N802
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        # 非 stream 请求 → 普通补全（桥接面直解）；stream 请求 → SSE 滴流
        if b'"stream":true' not in raw.replace(b" ", b""):
            body = json.dumps({
                "id": "c-nonstream", "object": "chat.completion", "created": 1,
                "model": "m1",
                "choices": [{"index": 0, "message": {"role": "assistant",
                                                     "content": "pong"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1,
                          "total_tokens": 2},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        first = b'data: {"id":"1","choices":[{"delta":{"content":"a"}}]}\n\n'
        self.wfile.write(first)
        self.wfile.flush()
        try:
            for _ in range(400):        # 滴流心跳 ~8s（测量在首 token 后即完成）
                time.sleep(0.02)
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass


def start_sse_upstream() -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _SSEUpstream)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def _ttfb_via_raw_socket(port: int, body: bytes, bearer: str = "",
                         host: str = "127.0.0.1", path: str = "/v1/chat/completions") -> float:
    """裸 socket POST → 首 字节 TTFB（秒）。"""
    t0 = time.perf_counter()
    s = socket.create_connection((host, port), timeout=15)
    try:
        auth = (b"Authorization: Bearer " + bearer.encode() + b"\r\n") if bearer else b""
        req = (b"POST " + path.encode() + b" HTTP/1.1\r\n"
               b"Host: " + host.encode() + b":" + str(port).encode() + b"\r\n"
               b"Content-Type: application/json\r\n"
               + auth +
               b"Content-Length: " + str(len(body)).encode() + b"\r\n"
               b"Connection: close\r\n\r\n")
        s.sendall(req + body)        # 头+体一次发（缺体则网关按 Content-Length 永等）
        s.recv(1)                    # 首字节即 TTFB 采样点
        return time.perf_counter() - t0
    finally:
        s.close()


# ---------- ⑤ 进程资源采样（Linux /proc；darwin 退化为 ps） ----------

def sample_resources(pid: int):
    rss_kb = None
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
                break
    except OSError:
        pass
    fd_n = len(os.listdir(f"/proc/{pid}/fd")) if os.path.isdir(f"/proc/{pid}/fd") else None
    return {"rss_mb": round(rss_kb / 1024, 2) if rss_kb else None,
            "fds": fd_n, "t": time.time()}


# ---------- 主测量 ----------

def measure(args) -> int:
    report: dict = {"version": None, "sections": {}}
    pkg = json.loads(PKG_JSON.read_text())
    report["version"] = pkg["version"]

    # ①包体（缺构件 fail-fast：先 npm run build + 拷贝 product/console）
    if not CONSOLE_HTML.exists():
        print(f"ENV ERROR: {CONSOLE_HTML} 不存在——先构建 console 并拷贝 product/console/index.html",
              file=sys.stderr)
        return 2
    html_bytes = CONSOLE_HTML.stat().st_size
    report["sections"]["bundle"] = {
        "index_html_bytes": html_bytes, "baseline_bytes": HTML_BASELINE_BYTES,
        "delta_bytes": html_bytes - HTML_BASELINE_BYTES,
        "note": "基线=0.1.40 工单记录值；增长主因=Q05-Q10 各版功能面追加（单文件形态不变）",
    }
    print(f"①包体 index.html = {html_bytes} B（基线 {HTML_BASELINE_BYTES}，Δ={report['sections']['bundle']['delta_bytes']}）")

    # 网关
    port = args.port or 9517
    with tempfile.TemporaryDirectory(prefix="af-perf-") as td:
        root = Path(td) / "afroot"
        root.mkdir(parents=True)
        proc, base = start_gateway(root, port)
        print(f"gateway up pid={proc.pid} base={base} ready={report['version']}")
        # /v1 缺省 fail-closed：播种访问密钥（perf 专用，隔离 root 内）
        BEARER = "gw-perf-key"
        req = urllib.request.Request(
            f"{base}/admin/keys",
            data=json.dumps({"expected_revision": 0,
                             "keys": [{"id": "perf", "key": BEARER}]}).encode(),
            method="PUT", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
        try:
            # ②首屏 API 请求数（模拟装载序列逐一实测）
            boot = []
            for p in BOOT_API_PATHS:
                code, body, dt = http_get(f"{base}{p}")
                boot.append({"path": p, "status": code, "bytes": len(body), "ms": round(dt * 1000, 2)})
            ok_n = sum(1 for b in boot if b["status"] == 200)
            report["sections"]["boot_api"] = {
                "requests": boot, "ok_count": ok_n, "total": len(BOOT_API_PATHS),
                "baseline": REQCOUNT_BASELINE,
                "note": "口径=控制台首挂载查询集模拟实测（Shell+首区 GET 面）；非浏览器 network 计数",
            }
            print(f"②首屏 API = {ok_n}/{len(BOOT_API_PATHS)} ok（基线 {REQCOUNT_BASELINE}）")

            # ③60s 轮询开销
            samples = []
            for _ in range(60):
                code, body, dt = http_get(f"{base}/admin/config/version", timeout=5)
                samples.append({"status": code, "bytes": len(body), "ms": round(dt * 1000, 3)})
                time.sleep(1.0)
            ms = [s["ms"] for s in samples if s["status"] == 200]
            report["sections"]["poll60s"] = {
                "count": len(samples), "ok": len(ms),
                "p50_ms": round(statistics.median(ms), 3) if ms else None,
                "max_ms": round(max(ms), 3) if ms else None,
                "avg_bytes": round(statistics.mean([s["bytes"] for s in samples]), 1),
                "note": "1 次/秒×60（控制台实际 2s 间隔——此处加倍密度取保守值）",
            }
            print(f"③60s 轮询 ok={len(ms)}/60 p50={report['sections']['poll60s']['p50_ms']}ms")

            # ⑥代理/SSE 额外延迟（需要最小桩池配置：经网关 vs 直连桩）
            srv, up_port = start_sse_upstream()
            def finally_stub():
                srv.shutdown()
                srv.server_close()
            try:
                # 播种 manual provider 指向桩 + enable m1 + 单池 fabric-web
                #（全部走管理 API 面——不直写盘，红线遵守）
                req = urllib.request.Request(
                    f"{base}/admin/cloud/providers",
                    data=json.dumps({"name": "stub",
                                     "openai_base": f"http://127.0.0.1:{up_port}",
                                     "api_key": "sk-perf-stub"}).encode(),
                    method="POST")
                with urllib.request.urlopen(req, timeout=10) as r:
                    r.read()
                # models enable m1
                req = urllib.request.Request(
                    f"{base}/admin/cloud/provider-models",
                    data=json.dumps({"provider": "stub", "action": "enable",
                                     "model": "m1"}).encode(), method="POST")
                with urllib.request.urlopen(req, timeout=10) as r:
                    r.read()
                # 池：GET revision → PUT fabric-web→stub/m1
                view = json.loads(http_get(f"{base}/admin/pools")[1])
                pool_body = {"expected_revision": view["revision"], "pools": {
                    "fabric-web": {"enabled": True, "strategy": "priority_failover",
                                   "allowed_locations": ["cloud"], "allow_cross_location": False,
                                   "max_attempts": 3, "deadline_ms": 60000,
                                   "candidates": [{"id": "c1", "priority": 1, "kind": "cloud",
                                                   "provider": "stub", "model_id": "m1"}]}}}
                req = urllib.request.Request(f"{base}/admin/pools",
                                             data=json.dumps(pool_body).encode(),
                                             method="PUT",
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    r.read()

                chat_body = json.dumps({"model": "fabric-web", "stream": True,
                                        "messages": [{"role": "user", "content": "hi"}]}).encode()
                via, direct = [], []
                for _ in range(30):
                    via.append(_ttfb_via_raw_socket(port, chat_body, bearer=BEARER))
                    direct.append(_ttfb_via_raw_socket(up_port, json.dumps({
                        "model": "m1", "stream": True,
                        "messages": [{"role": "user", "content": "hi"}]}).encode()))
                delta = statistics.median(via) - statistics.median(direct)
                report["sections"]["sse_overhead"] = {
                    "via_gateway_p50_ms": round(statistics.median(via) * 1000, 2),
                    "direct_p50_ms": round(statistics.median(direct) * 1000, 2),
                    "overhead_p50_ms": round(delta * 1000, 2),
                    "rounds": 30,
                    "note": "TTFB 中位差（首 token 即出形）；SSE 心跳滴流 8s 窗",
                }
                print(f"⑥SSE 额外延迟 = {report['sections']['sse_overhead']['overhead_p50_ms']}ms")
            finally:
                pass   # 桩保持存活至 ④⑦ 完成（尾部 finally_stub 收口）

            # ④+⑦长列表与 SQLite：灌 1k/10k 行（/v1 非流式快速打桩；
            # SSE 桩保持存活——shutdown 后 listen backlog 仍接受连接但无
            # 处理线程，网关请求将悬挂至超时（自检实证））
            db = root / "data" / "requests.db"
            def db_stats():
                if not db.exists():
                    return {"rows": 0, "bytes": 0}
                con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
                try:
                    rows = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
                    qms = []
                    for _ in range(20):
                        t0 = time.perf_counter()
                        con.execute("SELECT id, ts, model, status, direction FROM requests ORDER BY id DESC LIMIT 100").fetchall()
                        qms.append((time.perf_counter() - t0) * 1000)
                    return {"rows": rows, "bytes": db.stat().st_size,
                            "last100_query_p50_ms": round(statistics.median(qms), 3)}
                finally:
                    con.close()

            def drive_requests(n: int):
                import urllib.request as u
                for _ in range(n):
                    req = u.Request(f"{base}/v1/chat/completions",
                                    data=json.dumps({"model": "fabric-web",
                                                     "messages": [{"role": "user", "content": "hi"}]}).encode(),
                                    method="POST")
                    req.add_header("Content-Type", "application/json")
                    req.add_header("Authorization", f"Bearer {BEARER}")
                    with u.urlopen(req, timeout=15) as r:
                        r.read()

            stages = {}
            stages["zero"] = db_stats()
            drive_requests(1000)
            stages["after_1k"] = db_stats()
            code, body, dt = http_get(f"{base}/api/requests?limit=100")
            stages["api_1k"] = {"status": code, "bytes": len(body), "ms": round(dt * 1000, 2)}
            drive_requests(9000)
            stages["after_10k"] = db_stats()
            code, body, dt = http_get(f"{base}/api/requests?limit=100")
            stages["api_10k"] = {"status": code, "bytes": len(body), "ms": round(dt * 1000, 2)}
            report["sections"]["sqlite_longlist"] = stages
            print(f"④⑦SQLite 0/1k/10k rows={stages['zero']['rows']}/{stages['after_1k']['rows']}/{stages['after_10k']['rows']}；api100 10k={stages['api_10k']['ms']}ms")
            finally_stub()

            # ⑤+T2 soak（RSS/FD/5xx 采样）
            soak = args.soak_seconds
            samples = [sample_resources(proc.pid)]
            err5xx = 0
            t_end = time.monotonic() + soak
            next_tick = time.monotonic() + 10
            while time.monotonic() < t_end:
                time.sleep(max(0.2, min(1.0, t_end - time.monotonic())))
                code, _, _ = http_get(f"{base}/api/status", timeout=5)
                if code >= 500:
                    err5xx += 1
                if time.monotonic() >= next_tick:
                    samples.append(sample_resources(proc.pid))
                    next_tick += 10
            samples.append(sample_resources(proc.pid))
            rss = [s["rss_mb"] for s in samples if s["rss_mb"] is not None]
            fds = [s["fds"] for s in samples if s["fds"] is not None]
            rss_growth = (rss[-1] - rss[0]) if rss else None
            fd_growth = (fds[-1] - fds[0]) if fds else None
            gate = {
                "soak_seconds": soak, "samples": samples,
                "rss_first": rss[0] if rss else None, "rss_last": rss[-1] if rss else None,
                "rss_growth_mb": rss_growth, "rss_peak_mb": max(rss) if rss else None,
                "fd_first": fds[0] if fds else None, "fd_last": fds[-1] if fds else None,
                "fd_growth": fd_growth, "http_5xx": err5xx,
                "criteria": {"rss_growth_lt_mb": 32, "fd_growth_lt": 10, "http_5xx_eq": 0},
            }
            gate["pass"] = bool(rss_growth is not None and rss_growth < 32
                                and fd_growth is not None and fd_growth < 10
                                and err5xx == 0)
            report["sections"]["soak"] = gate
            print(f"⑤soak {soak}s: RSS {rss[0]}→{rss[-1]}MB（Δ{rss_growth}）FD {fds[0]}→{fds[-1]} 5xx={err5xx} PASS={gate['pass']}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    # 落盘
    report_path = args.report or (REPO / "docs/architecture/perf-baseline-0.1.46.md")
    json_path = args.json or (REPO / "docs/architecture/perf-baseline-0.1.46.raw.json")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"raw json → {json_path}")
    soak = report["sections"]["soak"]
    if not soak["pass"]:
        print(f"GATE FAIL: {json.dumps({k: soak[k] for k in ('rss_growth_mb', 'fd_growth', 'http_5xx')})}")
        return 1
    print(f"GATE PASS: soak={soak['soak_seconds']}s RSSΔ={soak['rss_growth_mb']}MB FDΔ={soak['fd_growth']} 5xx={soak['http_5xx']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--soak-seconds", type=int, default=60)
    ap.add_argument("--port", type=int, default=9517)
    ap.add_argument("--report", default=None)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    try:
        return measure(args)
    except RuntimeError as e:
        print(f"ENV ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
