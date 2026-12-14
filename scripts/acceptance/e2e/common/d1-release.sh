# Q13 T2（0.1.34 #142 D3）：发布链韧性仿真——「在册后断网」「制品暂不可取」
# 两景钉探针未知状态语义（只重查+有界退避+诊断留痕；勿误判「写未落可重发」）。
# stub registry=本地 python（D1_PORT，fixtures 序列化+trap 登记——Mac 非阻塞
# 建议收编）；探针以短窗（6s/步1s）跑，断言 rc 与诊断面。
# 场景控制文件：up=元数据+制品全可；art404=元数据可、制品 404；down=进程死（断网）。
D1_SCEN="$T/d1-scenario"
D1_PKGF="$T/d1-packument.json"
printf 'stall' > "$D1_SCEN"
cat > "$D1_PKGF" <<'JSOND1'
{"name":"@atlaswork/atlasfabric",
 "time":{"0.1.99":"2026-12-14T00:00:00.000Z"},
 "versions":{"0.1.99":{"name":"@atlaswork/atlasfabric","version":"0.1.99",
   "dist":{"tarball":"http://127.0.0.1:D1PORT/@atlaswork/atlasfabric/-/atlasfabric-0.1.99.tgz",
           "attestations":{"url":"http://127.0.0.1:D1PORT/attestations"}}}}}
JSOND1
# BSD sed（darwin）`-i` 必带空后缀参（GNU 裸 `-i` 即原地）——#124 D1 同族
# 平台差异第 N 例；portable 形：先写替换后件再 mv（零平台分叉）。
sed "s/D1PORT/$D1_PORT/g" "$D1_PKGF" > "$D1_PKGF.new" && mv "$D1_PKGF.new" "$D1_PKGF"
python3 - "$D1_PORT" "$D1_SCEN" "$D1_PKGF" <<'PYD1' &
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port, scen_path, pkg_path = int(sys.argv[1]), sys.argv[2], sys.argv[3]
packument = open(pkg_path, "rb").read()

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass
    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)
    def do_GET(self):
        scen = open(scen_path).read().strip() if __import__("os").path.exists(scen_path) else "stall"
        if ".tgz" in self.path:
            if scen == "art404":
                self._send(404, b'{"error":"Not found"}')
            elif scen == "stall":
                # 挂起传输：headers+部分体后 hold——probe curl 期内被断网
                import time
                self.send_response(200)
                self.send_header("Content-Length", "1000000")
                self.end_headers()
                self.wfile.write(b"partial")
                self.wfile.flush()
                time.sleep(300)
            else:
                self._send(200, b"fake-tgz-bytes", "application/x-tar")
        elif "@atlaswork" in self.path:
            self._send(200, packument)
        else:
            self._send(404, b"{}")

ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
PYD1
D1_SRV=$!
echo "$D1_SRV" >> "$T/.pids"
for _ in $(seq 1 30); do
  curl -sf -o /dev/null "http://127.0.0.1:$D1_PORT/@atlaswork%2fatlasfabric" 2>/dev/null && break
  sleep 0.1
done

PROBE_D1="$SCRIPT_DIR/release-probe.sh"
[ -f "$PROBE_D1" ] || fail_exit "d1 release-probe.sh 缺失"

# 景1：在册后断网——probe 已取得元数据后 stub 进程死（断网）；未知状态语义
# =rc1+超窗诊断+最后状态「在册」，不得误判「写未落可安全重发」。
RELEASE_PROBE_STEP=1 bash "$PROBE_D1" 0.1.99 --skip-install --timeout 6 \
  --registry "http://127.0.0.1:$D1_PORT" >"$T/d1a.log" 2>&1 &
D1_P1=$!
# 确定时序：等 probe 日志出现「①元数据在册」（≤8s）再断网——CI npm 冷启慢
# 不得让断网先于元数据确认（否则探针死于元数据期=测不到制品挂起面）
for _ in $(seq 1 80); do
  grep -q "①元数据在册" "$T/d1a.log" 2>/dev/null && break
  sleep 0.1
done
kill "$D1_SRV" 2>/dev/null || true
wait "$D1_P1" || D1_RC1=$?
D1_RC1=${D1_RC1:-0}
[ "$D1_RC1" -eq 1 ] || fail_exit "d1 景1 断网应 rc1 未知状态（实得 ${D1_RC1}——rc0=假绿，rc2=误判确定性错误）"
grep -q "TIMEOUT" "$T/d1a.log" || fail_exit "d1 景1 应留超窗标记"
grep -q "在册" "$T/d1a.log" || fail_exit "d1 景1 诊断应含最后已知状态「在册」（元级先行证据）"
pass "d1 景1 在册后断网→rc1 未知状态+最后状态诊断（不误判写未落）"

# 景2：制品暂不可取——元数据可、制品 404；探针停在②态超窗，诊断留「末次 HTTP=404」。
printf 'art404' > "$D1_SCEN"
python3 - "$D1_PORT" "$D1_SCEN" "$D1_PKGF" <<'PYD1' &
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port, scen_path, pkg_path = int(sys.argv[1]), sys.argv[2], sys.argv[3]
packument = open(pkg_path, "rb").read()

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass
    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)
    def do_GET(self):
        scen = open(scen_path).read()
        if ".tgz" in self.path:
            self._send(404, b'{"error":"Not found"}')
        elif "@atlaswork" in self.path:
            self._send(200, packument)
        else:
            self._send(404, b"{}")

ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
PYD1
D1_SRV2=$!
echo "$D1_SRV2" >> "$T/.pids"
for _ in $(seq 1 30); do
  curl -sf -o /dev/null "http://127.0.0.1:$D1_PORT/@atlaswork%2fatlasfabric" 2>/dev/null && break
  sleep 0.1
done
D1_RC2=0
RELEASE_PROBE_STEP=1 bash "$PROBE_D1" 0.1.99 --skip-install --timeout 6 \
  --registry "http://127.0.0.1:$D1_PORT" >"$T/d1b.log" 2>&1 || D1_RC2=$?
[ "$D1_RC2" -eq 1 ] || fail_exit "d1 景2 制品不可取应 rc1（实得 ${D1_RC2}）"
grep -q "末次 HTTP=404" "$T/d1b.log" || fail_exit "d1 景2 诊断应留末次 HTTP=404"
grep -q "在册" "$T/d1b.log" || fail_exit "d1 景2 诊断应含元数据在册（区分①②两态）"
pass "d1 景2 制品暂不可取→rc1+「末次 HTTP=404」诊断（元/制品两态分列）"
