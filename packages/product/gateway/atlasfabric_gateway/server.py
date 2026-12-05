# 网关 HTTP 面（实施计划 Task 3）：管理 API（CAS）+ 双协议推理代理 + 请求日志查询。
# 语义契约：401 invalid_api_key / 404 no_route / 400 invalid_json|invalid_config /
# 409 revision_conflict / 502 upstream_unreachable；代理响应统一 close-delimited 字节透传。
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, config, proxy
from . import engines as engine_mod
from . import observability as obs
from .observability import AnomalyCollector
from .requestlog import RequestLog

CHAT_COMPLETIONS = "/v1/chat/completions"
ANTHROPIC_MESSAGES = "/v1/messages"
INFERENCE_PATHS = (CHAT_COMPLETIONS, ANTHROPIC_MESSAGES)


class GatewayServer(ThreadingHTTPServer):
    # SO_REUSEADDR：允许停启后立即重绑同口（前轮连接的 TIME_WAIT 不阻塞监听）；
    # 对「活监听」的占用仍报错（exit 3 语义不变，posix 不因 REUSEADDR 抢占监听）。
    allow_reuse_address = True
    daemon_threads = True


def _default_console_path() -> Path:
    # 单文件控制台位于包根 console/index.html（gateway/ 的兄弟目录）。
    return Path(__file__).resolve().parent.parent.parent / "console" / "index.html"


def make_server(root: Path, host: str, port: int, token: str, log: RequestLog | None,
                console_path: Path | None = None) -> GatewayServer:
    """组装网关服务；log=None 时在 <root>/data/requests.db 自建请求日志；
    console_path 缺省取包内 console/index.html（测试可注入）。"""
    root = Path(root)
    log = log if log is not None else RequestLog(root / "data" / "requests.db")
    console_file = Path(console_path) if console_path is not None else _default_console_path()
    started_at = config.now_iso()
    # 引擎管理器（③-2）：网关进程内单实例；跨进程由 gateway.lock 单写者保证。
    mgr = engine_mod.EngineManager(root)
    anomalies = AnomalyCollector()  # ③-3：纯内存环形缓冲；引擎健康断连事件经 sink 注入
    mgr.anomaly_sink = anomalies.record

    # 观测面脱敏（终审 Important）：model 值若与任何已知凭据相同（客户端误配置把
    # 密钥填进模型字段），日志/异常/指标一律以 [redacted] 呈现；路由仍用原值。
    # 凭据集带 1s TTL 缓存：避免每请求三次配置读，密钥轮换 1s 内生效。
    _secrets_cache: list = [0.0, set()]  # [epoch, set]

    def _known_secrets() -> set:
        now = time.time()
        if now - _secrets_cache[0] > 1.0:
            s: set = set()
            try:
                s |= {k.get("key") for k in config.read_keys(root).get("keys", []) if k.get("key")}
                s |= {u.get("api_key") for u in config.read_upstreams(root).get("upstreams", {}).values()
                      if u.get("api_key")}
                s |= {e.get("api_key") for e in config.read_engines(root).get("engines", {}).values()
                      if e.get("api_key")}
            except Exception:
                pass  # 配置读取失败不扰观测（脱敏按当前已知集）
            _secrets_cache[0] = now
            _secrets_cache[1] = s
        return _secrets_cache[1]

    def _scrub_model(model):
        if isinstance(model, str) and model and model in _known_secrets():
            return "[redacted]"
        return model

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"atlasfabric/{__version__}"

        def log_message(self, fmt, *args):  # 产品默认静默，stderr 不留噪音
            pass

        # ---------- 响应助手 ----------
        def _json(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            return self.rfile.read(length) if length > 0 else b""

        def _serve_console(self) -> None:
            # GET / 伺服单文件控制台（start 输出的 console_url 指向此处）。
            # 不入请求日志（静态资源，非推理/管理事件）。
            try:
                body = console_file.read_bytes()
            except OSError:
                self._json(404, {"error": "console_missing",
                                 "detail": f"控制台文件缺失: {console_file}"
                                           "（重新安装或重跑 node scripts/build-product.mjs）"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _record(self, route: str, model, upstream, status: int,
                    duration_ms: int, request_bytes: int, response_bytes: int,
                    error: str | None = None, *, ttft_ms: int | None = None,
                    tokens_in: int = 0, tokens_in_cached: int = 0,
                    tokens_out: int = 0) -> None:
            log.record(route=route, model=_scrub_model(model), upstream=upstream, status=status,
                       duration_ms=duration_ms, request_bytes=request_bytes,
                       response_bytes=response_bytes, error=error, ttft_ms=ttft_ms,
                       tokens_in=tokens_in, tokens_in_cached=tokens_in_cached,
                       tokens_out=tokens_out)

        def _emit(self, category: str, severity: str, model, status_code,
                  message: str, possible_cause: str, detail: str | None = None) -> None:
            # ③-3 异常发射点：只带元数据（model/status/code），不带请求体与密钥；
            # model 值若与任何已知凭据相同（误配置）一并遮蔽（终审 Important）
            anomalies.record(category=category, severity=severity, model=_scrub_model(model),
                             message=message, status_code=status_code,
                             possible_cause=possible_cause, detail=detail)

        # ---------- 路由 ----------
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/healthz":
                self._json(200, {"ok": True})
            elif path == "/":
                self._serve_console()
            elif path == "/api/status":
                view = config.read_upstreams(root)
                self._json(200, {
                    "name": "atlasfabric",
                    "version": __version__,
                    "started_at": started_at,
                    "root": str(root),
                    "upstreams": len(view["upstreams"]),
                    "requests_total": log.total(),
                })
            elif path == "/admin/upstreams":
                self._json(200, config.read_upstreams(root))
            elif path == "/admin/keys":
                self._json(200, config.read_keys(root))
            elif path == "/admin/engines":
                self._json(200, config.read_engines(root))
            elif path == "/api/engines":
                self._json(200, mgr.view(config.read_engines(root)["engines"]))
            elif path == "/api/gpu":
                self._json(200, mgr.gpu_view(config.read_engines(root)["engines"]))
            elif path == "/api/requests":
                self._handle_requests_list()
            elif path == "/api/anomalies":
                q = parse_qs(urlsplit(self.path).query)
                since = float((q.get("since") or ["0"])[0])
                limit = int((q.get("limit") or ["100"])[0])
                category = (q.get("category") or [None])[0]
                severity = (q.get("severity") or [None])[0]
                events = anomalies.query(since=since, limit=max(0, min(limit, 500)),
                                         category=category, severity=severity)
                self._json(200, {"events": [e.as_dict() for e in events],
                                 "count": len(events)})
            elif path == "/api/metrics":
                q = parse_qs(urlsplit(self.path).query)
                window, from_ts = obs.resolve_window((q.get("window") or [None])[0])
                to_ts = config.now_iso()
                stats = obs.aggregate_metrics(log.window_rows(from_ts), window, from_ts, to_ts)
                self._json(200, stats)
            elif path == "/metrics":
                # 抓取快路径（终审 Important）：SQL 直聚不物化全史行、不算不导出的分位数，
                # 避免在写锁内长读阻塞记账；anomalies_total 用生命周期累计（counter 语义）
                stats = log.window_stats(None)
                engines_cfg = config.read_engines(root)["engines"]
                owned = sum(1 for e in mgr.view(engines_cfg)["engines"].values()
                            if e.get("ownership") == "owned")
                text = obs.render_prometheus(stats, anomalies.count(), anomalies.totals_by(),
                                             owned, __version__)
                body = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_PUT(self):
            path = urlsplit(self.path).path
            body = self._read_body()
            if path == "/admin/upstreams":
                self._handle_put_upstreams(body)
            elif path == "/admin/keys":
                self._handle_put_keys(body)
            elif path == "/admin/engines":
                self._handle_put_engines(body)
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_POST(self):
            path = urlsplit(self.path).path
            if path in INFERENCE_PATHS:
                self._handle_inference(path)
            elif path == "/admin/engines/switch":
                self._handle_engines_switch(self._read_body())
            elif path == "/admin/ops/reconcile":
                self._eng_call(lambda: mgr.reconcile(config.read_engines(root)["engines"]))
            elif path == "/admin/ops/reset":
                self._eng_call(lambda: mgr.reset(config.read_engines(root)["engines"]))
            elif path.startswith("/admin/engines/"):
                self._handle_engine_action(path)
            else:
                self._json(404, {"error": "not_found", "path": path})

        # ---------- 管理：CAS 写入 ----------
        def _handle_put_upstreams(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_upstreams(payload.get("upstreams"))
            if not issues:
                # 模型冲突双向 fail-closed（计划 R1）：upstream 不得与自有引擎声明同一模型。
                issues = _engine_upstream_model_conflicts(
                    config.read_engines(root)["engines"], payload.get("upstreams"))
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            try:
                revision = config.write_upstreams(root, payload["upstreams"], expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        def _handle_put_keys(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_keys(payload.get("keys"))
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            try:
                revision = config.write_keys(root, payload["keys"], expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        # ---------- 引擎配置域（③-2 Task 1） ----------
        def _handle_put_engines(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_engines(payload.get("engines"))
            if not issues:
                issues = _engine_upstream_model_conflicts(
                    payload.get("engines"), config.read_upstreams(root)["upstreams"])
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            try:
                revision = config.write_engines(root, payload["engines"], expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        # ---------- 引擎生命周期（③-2 Task 3） ----------
        _ENGINE_ACTIONS = ("start", "stop", "sleep", "wake", "adopt")

        def _eng_call(self, fn) -> None:
            try:
                self._json(200, fn())
            except engine_mod.EngineOpError as exc:
                self._json(exc.http, {"error": exc.code, "detail": exc.detail, **exc.extra})
                if exc.http == 409:
                    # 管理面真实 409（生命周期互斥拒绝）也入异常账（终审 Important）
                    self._emit("config", "info", None, 409,
                               f"{exc.code}（生命周期操作并发冲突，稍后重试）",
                               "管理面并发持有生命周期互斥", exc.detail)

        def _handle_engine_action(self, path: str) -> None:
            parts = path.split("/")  # /admin/engines/<id>/<action>
            if len(parts) != 5 or parts[4] not in self._ENGINE_ACTIONS:
                self._json(404, {"error": "not_found", "path": path})
                return
            eid, action = parts[3], parts[4]
            engines_cfg = config.read_engines(root)["engines"]
            spec = engines_cfg.get(eid)
            if spec is None:
                self._json(404, {"error": "no_such_engine", "engine": eid})
                return
            self._eng_call(lambda: getattr(mgr, action)(eid, spec))

        def _handle_engines_switch(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            target = payload.get("target")
            if not isinstance(target, str) or not target:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["target must be an engine id or \"idle\""]})
                return
            self._eng_call(lambda: mgr.switch(target, config.read_engines(root)["engines"]))

        # ---------- 请求日志查询 ----------
        def _handle_requests_list(self) -> None:
            qs = parse_qs(urlsplit(self.path).query)
            try:
                limit = int(qs.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            limit = max(1, min(limit, 500))
            self._json(200, {"requests": log.recent(limit)})

        # ---------- 双协议推理代理 ----------
        def _handle_inference(self, path: str) -> None:
            t0 = time.monotonic()
            body = self._read_body()
            try:
                payload = json.loads(body)
                model = payload.get("model") if isinstance(payload, dict) else None
            except json.JSONDecodeError:
                # 记账先于响应：HTTP/1.1 + Content-Length 下客户端收到体即继续，
                # 先 _json 后记账会让紧跟的 /api/requests、/api/anomalies 查询读到旧账
                self._record(path, None, None, 400, _ms(t0), len(body), 0, "invalid_json")
                self._emit("config", "info", None, 400, "invalid_json",
                           "请求体不是合法 JSON（客户端序列化问题）")
                self._json(400, {"error": "invalid_json"})
                return

            key = ""
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer "):
                key = auth[len("Bearer "):].strip()
            valid = {k.get("key") for k in config.read_keys(root).get("keys", [])}
            if not key or key not in valid:
                self._record(path, model, None, 401, _ms(t0), len(body), 0, "invalid_api_key")
                self._emit("auth", "warning", model, 401, "invalid_api_key 拒绝",
                           "密钥缺失或不在授权清单（检查 agent 配置的 key）")
                self._json(401, {"error": "invalid_api_key"})
                return

            # 引擎路由优先（③-2）：模型被自有引擎声明时按引擎态处置，不落 upstream
            engines_cfg = config.read_engines(root)["engines"]
            eng_id = next((eid for eid, s in engines_cfg.items()
                           if model in s.get("models", [])), None)
            if eng_id is not None:
                es = engines_cfg[eng_id]
                if mgr.switch_target is not None and mgr.switch_target != eng_id:
                    self._record(path, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_switching")
                    self._emit("routing", "warning", model, 503, "switching（引擎切换进行中）",
                               "模型切换未完成（Retry-After 后重试）", f"engine={eng_id}")
                    self._json(503, {"error": "switching", "model": model},
                               headers={"Retry-After": "30"})
                    return
                try:
                    kind, _ = mgr.classify(eng_id, es)
                except engine_mod.EngineOpError as exc:
                    if exc.http == 409:
                        self._emit("config", "info", model, 409, exc.code,
                                   "生命周期操作并发冲突（操作方为管理面）", f"engine={eng_id}")
                    self._json(exc.http, {"error": exc.code, "detail": exc.detail})
                    return
                if mgr.store.get_sleeping() == eng_id:
                    self._record(path, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_sleeping")
                    self._emit("routing", "info", model, 503, "engine_sleeping",
                               "引擎处于睡眠态（经控制台 wake 或直接请求唤醒）", f"engine={eng_id}")
                    self._json(503, {"error": "engine_sleeping", "engine": eng_id})
                    return
                if kind == "foreign":
                    self._record(path, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_foreign")
                    self._emit("routing", "info", model, 503, "engine_foreign",
                               "引擎端口被外部进程持有（AF 不越权处置）", f"engine={eng_id}")
                    self._json(503, {"error": "engine_foreign", "engine": eng_id,
                                     "detail": "端口由非 AF 账本进程持有（只读观测）"})
                    return
                if kind != "owned":
                    self._record(path, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_unavailable")
                    self._emit("routing", "warning", model, 503, "engine_unavailable",
                               "引擎未启动（控制台启动或检查引擎配置）", f"engine={eng_id}")
                    self._json(503, {"error": "engine_unavailable", "engine": eng_id,
                                     "detail": "引擎未运行（控制台可启动）"})
                    return
                target_id = eng_id
                base_url = f"http://127.0.0.1:{es['port']}"
                eng_key = es.get("api_key") or ""
            else:
                view = config.read_upstreams(root)
                found = next(((uid, spec) for uid, spec in view["upstreams"].items()
                              if model in spec.get("models", [])), None)
                if found is None:
                    self._record(path, model, None, 404, _ms(t0), len(body), 0, "no_route")
                    self._emit("routing", "warning", model, 404, "no_route",
                               "模型未声明于任何引擎或上游（检查路由配置）")
                    self._json(404, {"error": "no_route", "model": model})
                    return
                target_id, upstream = found
                base_url = upstream["base_url"]
                eng_key = upstream["api_key"]

            if path == ANTHROPIC_MESSAGES:
                headers = {"Content-Type": "application/json",
                           "anthropic-version": "2023-06-01"}
                if eng_key:
                    headers["x-api-key"] = eng_key
            else:
                headers = {"Content-Type": "application/json"}
                if eng_key:
                    headers["Authorization"] = f"Bearer {eng_key}"

            try:
                resp = proxy.forward(base_url, path, body, headers)
            except proxy.UpstreamUnreachable as exc:
                self._record(path, model, target_id, 502, _ms(t0), len(body), 0,
                             "upstream_unreachable")
                self._emit("model", "error", model, 502, "upstream_unreachable",
                           "上游引擎/服务不可达（检查进程与端口）", f"target={target_id}")
                self._json(502, {"error": "upstream_unreachable", "detail": str(exc)})
                return

            # 统一 close-delimited 透传：Content-Type 原样、逐块写回、字节序保真
            is_sse = "event-stream" in (resp.content_type or "").lower()
            scanner = obs.SseUsageScanner(t0)  # TTFT 起点 = 请求受理时刻
            acc = bytearray()  # 非 SSE 响应体累积（上限内）供 usage 解析；超限即停采不扰透传
            _USAGE_CAP = 1 << 20
            self.close_connection = True
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type or "application/json")
            self.end_headers()
            sent = 0
            first = True
            client_broken = False
            upstream_broken = False
            try:
                for chunk in resp.iter_chunks():
                    if first:
                        scanner.mark_first_byte()
                        first = False
                    if is_sse:
                        scanner.feed(chunk)
                    elif len(acc) < _USAGE_CAP:
                        acc += chunk
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        # 客户端断写不得记成功（终审 Important）：上游 status/usage 保留，
                        # error 明确；上游连接由 iter_chunks 的 finally 收口
                        client_broken = True
                        break
                    sent += len(chunk)
            except OSError:
                upstream_broken = True  # 上游中断：已透传部分有效，中断计入错误
            if is_sse:
                tokens_in, tokens_cached, tokens_out = scanner.result
            else:
                tokens_in, tokens_cached, tokens_out = obs.parse_usage(bytes(acc), resp.content_type or "")
            ttft = scanner.ttft_ms
            error = ("client_write_failed" if client_broken
                     else ("upstream_disconnected" if upstream_broken else None))
            self._record(path, model, target_id, resp.status, _ms(t0), len(body), sent,
                         error, ttft_ms=ttft, tokens_in=tokens_in,
                         tokens_in_cached=tokens_cached, tokens_out=tokens_out)

    srv = GatewayServer((host, port), Handler)
    srv.mgr = mgr  # 测试/视图经 server.mgr 访问互斥态（switch_target 等）
    srv.anomalies = anomalies  # ③-3：异常缓冲（测试与诊断入口）
    return srv


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _validate_upstreams(upstreams) -> list[str]:
    if not isinstance(upstreams, dict):
        return ["upstreams must be an object"]
    issues: list[str] = []
    for uid, spec in upstreams.items():
        if not isinstance(uid, str) or not uid:
            issues.append("upstream id must be a non-empty string")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{uid}: upstream must be an object")
            continue
        base = spec.get("base_url")
        if not isinstance(base, str) or not (base.startswith("http://") or base.startswith("https://")):
            issues.append(f"{uid}: base_url must start with http:// or https://")
        if not isinstance(spec.get("api_key"), str) or not spec["api_key"]:
            issues.append(f"{uid}: api_key must be a non-empty string")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{uid}: models must be a non-empty list of strings")
    return issues


_VALID_GPU_ROLES = ("exclusive", "shared", "none")


def _validate_engines(engines) -> list[str]:
    if not isinstance(engines, dict):
        return ["engines must be an object"]
    issues: list[str] = []
    ports: dict[int, str] = {}
    models_seen: dict[str, str] = {}
    for eid, spec in engines.items():
        if not isinstance(eid, str) or not eid:
            issues.append("engine id must be a non-empty string")
            continue
        if eid == "idle":
            issues.append("engine id 'idle' is reserved（switch 逃生保留字）")  # M4
        if not isinstance(spec, dict):
            issues.append(f"{eid}: engine must be an object")
            continue
        if not isinstance(spec.get("type"), str) or not spec["type"]:
            issues.append(f"{eid}: type must be a non-empty string")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{eid}: models must be a non-empty list of strings")
        else:
            for m in models:  # M1：引擎间模型重复 fail-closed（路由不得静默先到者优先）
                if m in models_seen:
                    issues.append(f"model_conflict: {m} declared in engines "
                                  f"{models_seen[m]} and {eid}")
                else:
                    models_seen[m] = eid
        port = spec.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            issues.append(f"{eid}: port must be an integer in [1024, 65535]")
        elif port in ports:
            issues.append(f"port_conflict: {eid} and {ports[port]} share port {port}")
        else:
            ports[port] = eid
        if spec.get("gpu_role") not in _VALID_GPU_ROLES:
            issues.append(f"{eid}: gpu_role must be one of exclusive/shared/none")
        launch = spec.get("launch")
        if not isinstance(launch, dict) or not isinstance(launch.get("argv"), list) or \
                not launch["argv"] or not all(isinstance(a, str) and a for a in launch["argv"]):
            issues.append(f"{eid}: launch.argv must be a non-empty list of strings")
        else:
            env = launch.get("env", {})
            if not isinstance(env, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
                issues.append(f"{eid}: launch.env must be an object of string to string")
        sleep = spec.get("sleep")
        if sleep is not None and \
                (not isinstance(sleep, dict) or not isinstance(sleep.get("enabled"), bool)):
            issues.append(f"{eid}: sleep must be an object with boolean enabled")
        rt = spec.get("ready_timeout")  # M3：类型化——非数字会在账本写入后 ValueError 漏杀子进程
        if rt is not None and (isinstance(rt, bool) or not isinstance(rt, int) or rt < 1):
            issues.append(f"{eid}: ready_timeout must be a positive integer")
        api_key = spec.get("api_key")
        if api_key is not None and not isinstance(api_key, str):
            issues.append(f"{eid}: api_key must be a string")
    return issues


def _engine_upstream_model_conflicts(engines, upstreams) -> list[str]:
    declared: dict[str, str] = {}
    for uid, spec in (upstreams or {}).items():
        for m in spec.get("models", []):
            declared.setdefault(m, f"upstream {uid}")
    issues: list[str] = []
    for eid, spec in (engines or {}).items():
        for m in spec.get("models", []):
            if m in declared:
                issues.append(f"model_conflict: {m} declared in engine {eid} and {declared[m]}")
    return issues


def _validate_keys(keys) -> list[str]:
    if not isinstance(keys, list):
        return ["keys must be a list"]
    issues: list[str] = []
    for i, entry in enumerate(keys):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
            issues.append(f"keys[{i}]: id must be a non-empty string")
        if not isinstance(entry, dict) or not isinstance(entry.get("key"), str) or not entry["key"]:
            issues.append(f"keys[{i}]: key must be a non-empty string")
    return issues
