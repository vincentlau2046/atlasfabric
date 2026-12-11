#!/usr/bin/env python3
"""e2e 合成 OAuth 提供方桩（块10 O4 S7 步 35）：本地随机端口（--port 0）起
合成 OAuth 端点——device code / token（device + refresh 双 grant）/ revoke /
quota_window——加控制面（/_approve、/_stats）。语义对齐单测 fixture
（tests/test_block10_s2_oauth_flow.py FakeOAuthServer）：PKCE S256 配对校验、
refresh 严格轮转、interval=0 即时轮询。全部内容合成（脱敏红线：合成 token/
合成 user_code/合成窗口；无真实凭据/域名/provider 组合）；全程本机回环，
不外连（A09 离线约束——真实授权流归用户手工验收，不入 CI/不入仓）。

stdout 首行输出 `listening-port <port>` 供 harness 取实际端口。"""
import argparse
import base64
import hashlib
import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

# 进程内状态（单实例桩；计数供 /_stats 断言）
STATE = {
    "seq": 0,            # 已签发 token 代数
    "device_seq": 0,     # 已登记 device grant 数
    "device": {},        # device_code -> {user_code, challenge, method, approved}
    "valid_refresh": set(),  # 当前有效 refresh_token 集（严格轮转）
    "device_token_calls": 0,
    "refresh_calls": 0,
    "window_auths": 0,
    "revokes": 0,
    "expires_in": 1,     # 合成 access 寿命（秒）——缺省 1s 使窗口查询必然触发单飞刷新
}

# 合成 5h/周配额窗口（无真实 provider 形态）
WINDOW = {"five_hour": {"used_percent": 20.0,
                        "resets_at": "2026-12-11T20:00:00Z"},
          "weekly": {"used_percent": 5.0}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _form(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8") if n else ""
        return dict(urllib.parse.parse_qsl(raw, keep_blank_values=True))

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            self._json(200, {"ok": True, "stub": "oauth"})
            return
        if path.endswith("/api/codex/quota_window"):
            STATE["window_auths"] += 1
            auth = self.headers.get("Authorization") or ""
            if not auth.startswith("Bearer synthetic-access-"):
                self._json(401, {"error": "invalid_token"})
                return
            self._json(200, WINDOW)
            return
        if path == "/_stats":
            self._json(200, {k: (sorted(v) if isinstance(v, set) else v)
                             for k, v in STATE.items() if k != "device"})
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/_approve":
            n = 0
            for rec in STATE["device"].values():
                if not rec["approved"]:
                    rec["approved"] = True
                    n += 1
            self._json(200, {"approved": n})
            return
        if path.endswith("/oauth/device/code"):
            data = self._form()
            STATE["device_seq"] += 1
            device_code = f"synthetic-device-code-{STATE['device_seq']}"
            user_code = f"SYN-{STATE['device_seq']:04d}"
            STATE["device"][device_code] = {
                "user_code": user_code,
                "challenge": data.get("code_challenge"),
                "method": data.get("code_challenge_method"),
                "approved": False,
            }
            port = self.server.server_address[1]
            self._json(200, {"device_code": device_code,
                             "user_code": user_code,
                             "verification_uri":
                                 f"http://127.0.0.1:{port}/synthetic-device",
                             "interval": 0, "expires_in": 600})
            return
        if path.endswith("/oauth/token"):
            self._token(self._form())
            return
        if path.endswith("/oauth/revoke"):
            self._form()
            STATE["revokes"] += 1
            self._json(200, {"revoked": True})
            return
        self._json(404, {"error": "not_found"})

    def _issue(self):
        STATE["seq"] += 1
        body = {"access_token": f"synthetic-access-{STATE['seq']}",
                "refresh_token": f"synthetic-refresh-{STATE['seq']}",
                "token_type": "bearer", "expires_in": STATE["expires_in"],
                "scope": "codex"}
        STATE["valid_refresh"].add(body["refresh_token"])
        return (200, body)

    def _token(self, data):
        if data.get("grant_type") == DEVICE_GRANT:
            STATE["device_token_calls"] += 1
            rec = STATE["device"].get(data.get("device_code") or "")
            if rec is None:
                self._json(400, {"error": "invalid_grant"})
                return
            if not rec["approved"]:
                self._json(400, {"error": "authorization_pending"})
                return
            verifier = data.get("code_verifier") or ""
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
            if (rec["method"] != "S256" or not verifier
                    or challenge != rec["challenge"]):
                self._json(400, {"error": "invalid_grant"})
                return
            self._json(*self._issue())
            return
        if data.get("grant_type") == "refresh_token":
            STATE["refresh_calls"] += 1
            tok = data.get("refresh_token") or ""
            if tok not in STATE["valid_refresh"]:
                self._json(400, {"error": "invalid_grant"})
                return
            status, body = self._issue()  # 轮转先生效（新代入有效集）
            STATE["valid_refresh"].discard(tok)  # 严格轮转
            self._json(status, body)
            return
        self._json(400, {"error": "unsupported_grant_type"})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--expires-in", type=int, default=1,
                    help="合成 access 寿命秒数（缺省 1s：窗口查询触发刷新）")
    args = ap.parse_args()
    STATE["expires_in"] = args.expires_in
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"listening-port {httpd.server_address[1]}", flush=True)
    httpd.serve_forever()
