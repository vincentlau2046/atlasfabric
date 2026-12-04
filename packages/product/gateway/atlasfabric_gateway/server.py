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

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"atlasfabric/{__version__}"

        def log_message(self, fmt, *args):  # 产品默认静默，stderr 不留噪音
            pass

        # ---------- 响应助手 ----------
        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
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
                    error: str | None = None) -> None:
            log.record(route=route, model=model, upstream=upstream, status=status,
                       duration_ms=duration_ms, request_bytes=request_bytes,
                       response_bytes=response_bytes, error=error)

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
            elif path == "/api/requests":
                self._handle_requests_list()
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
                self._json(400, {"error": "invalid_json"})
                self._record(path, None, None, 400, _ms(t0), len(body), 0, "invalid_json")
                return

            key = ""
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer "):
                key = auth[len("Bearer "):].strip()
            valid = {k.get("key") for k in config.read_keys(root).get("keys", [])}
            if not key or key not in valid:
                self._json(401, {"error": "invalid_api_key"})
                self._record(path, model, None, 401, _ms(t0), len(body), 0, "invalid_api_key")
                return

            view = config.read_upstreams(root)
            target_id, target = next(
                ((uid, spec) for uid, spec in view["upstreams"].items()
                 if model in spec.get("models", [])),
                (None, None))
            if target is None:
                self._json(404, {"error": "no_route", "model": model})
                self._record(path, model, None, 404, _ms(t0), len(body), 0, "no_route")
                return

            if path == ANTHROPIC_MESSAGES:
                headers = {"Content-Type": "application/json",
                           "x-api-key": target["api_key"],
                           "anthropic-version": "2023-06-01"}
            else:
                headers = {"Content-Type": "application/json",
                           "Authorization": f"Bearer {target['api_key']}"}

            try:
                resp = proxy.forward(target["base_url"], path, body, headers)
            except proxy.UpstreamUnreachable as exc:
                self._json(502, {"error": "upstream_unreachable", "detail": str(exc)})
                self._record(path, model, target_id, 502, _ms(t0), len(body), 0,
                             "upstream_unreachable")
                return

            # 统一 close-delimited 透传：Content-Type 原样、逐块写回、字节序保真
            self.close_connection = True
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type or "application/json")
            self.end_headers()
            sent = 0
            try:
                for chunk in resp.iter_chunks():
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    sent += len(chunk)
            except OSError:
                pass  # 客户端先断：上游连接由 iter_chunks 的 finally 收口
            self._record(path, model, target_id, resp.status, _ms(t0), len(body), sent)

    return GatewayServer((host, port), Handler)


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
    for eid, spec in engines.items():
        if not isinstance(eid, str) or not eid:
            issues.append("engine id must be a non-empty string")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{eid}: engine must be an object")
            continue
        if not isinstance(spec.get("type"), str) or not spec["type"]:
            issues.append(f"{eid}: type must be a non-empty string")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{eid}: models must be a non-empty list of strings")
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
