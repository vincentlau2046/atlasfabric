# 26. 观测数据域导入（0.1.8 ④）：合成观测源 → 预览聚合 → 确认门 → 台账 → noop
#     夹具复用 ${IFROOT}：request_log.db（request_log 2 行 + device_power_samples 1 行）
#     + token-stats.json（1 源 1 天）——全部合成脱敏（if-model-* 为占位名）。
python3 - "$IFROOT" <<'PY'
import json, os, sqlite3, sys
root = sys.argv[1]
con = sqlite3.connect(root + "/request_log.db")
con.execute("CREATE TABLE request_log (id INTEGER PRIMARY KEY, req_id TEXT, key_name TEXT,"
            " model TEXT, status INTEGER, ttft_ms INTEGER, tokens_in INTEGER, tokens_out INTEGER,"
            " duration_ms INTEGER, route TEXT, cloud_provider TEXT, error TEXT, timestamp TEXT,"
            " ts TEXT, tokens_in_cached INTEGER)")
con.executemany(
    "INSERT INTO request_log (req_id,model,status,ttft_ms,tokens_in,tokens_out,duration_ms,"
    "route,timestamp,ts,tokens_in_cached) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    [("r-1", "if-model-a", 200, 120, 10, 5, 30, "/v1/chat/completions",
      "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", 2),
     ("r-2", "if-model-b", 200, 90, 8, 4, 25, "/v1/chat/completions",
      "2026-12-02T00:00:00Z", "2026-12-02T00:00:00Z", 0)])
con.execute("CREATE TABLE device_power_samples (ts TEXT, platform TEXT, accelerator TEXT,"
            " device_id TEXT, watts REAL, source TEXT)")
con.execute("INSERT INTO device_power_samples VALUES"
            " ('2026-12-01T00:00:00Z','e2e-os','gpu','gpu-0',42.5,'synthetic')")
con.commit()
con.close()
with open(os.path.join(root, "token-stats.json"), "w") as f:
    json.dump({"src-a": {"2026-12-01": {"if-model-a": {
        "prompt_tokens": 10, "prompt_tokens_cached": 2,
        "generation_tokens": 5, "requests": 1}}}}, f)
PY
# 26a 观测预览：聚合摘要（rows/models/device_rows/token 天数/密钥元数据）
P26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/preview" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\"}")"
P26V="$(printf '%s' "$P26" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.request_log.rows,j.request_log.models.length,j.power.device_rows,j.token_stats.days,j.security.count,j.security.migratable].join(' '))})")"
expect_eq "$P26V" "2 2 1 1 1 false" "26a 观测预览缺项（聚合/密钥元数据不符）"
# 26b 确认门：未确认 apply → 400
C26="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\"}")"
expect_eq "$C26" "400" "26b 未确认观测导入应 400"
# 26c confirmed → applied（metadata-only 台账）；重复 → noop
A26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\",\"confirmed\":true}")"
A26V="$(printf '%s' "$A26" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.status,j.summary.rows,j.summary.device_rows].join(' '))})")"
expect_eq "$A26V" "applied 2 1" "26c 观测导入 applied 缺项"
[ -f "$GW_ROOT/data/import_observability.json" ] || fail_exit "26c 观测台账未落盘"
[ "$(ls "$GW_ROOT/data"/*.db 2>/dev/null | wc -l | tr -d ' ')" = "1" ] || fail_exit "26c 观测域不得写入原始行库（metadata-only）"
N26="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"observability\",\"confirmed\":true}" | json_field status)"
expect_eq "$N26" "noop" "26d 同指纹重复观测导入应 noop"
pass "26 观测数据域导入（聚合预览/确认门/applied 台账 metadata-only/noop 幂等）"

# 27. 已装能力包清单导入域（0.1.8 ④）：packs/state.json（installed + failed/null-ownership）
python3 - "$IFROOT" <<'PY'
import json, os, sys
root = sys.argv[1]
os.makedirs(os.path.join(root, "packs"), exist_ok=True)
state = {
    "p-stub": {"pack_id": "llm.stub-echo", "pack_version": "0.1.0", "status": "installed",
               "stage": "ready", "installed_at": "2026-12-01T00:00:00Z",
               "ownership": {"gpu_devices": [], "role": "llm"}},
    "p-demo": {"pack_id": "vl.demo-pack", "pack_version": "0.1.0", "status": "failed",
               "stage": "failed", "error": "engine spawn failed", "installed_at": None,
               "ownership": None},
}
with open(os.path.join(root, "packs", "state.json"), "w") as f:
    json.dump(state, f)
PY
# 27a 包清单预览：2 包；catalog 比对 stub-echo 在册 / demo-pack 不在册
P27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/preview" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\"}")"
P27V="$(printf '%s' "$P27" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const m=Object.fromEntries(j.catalog_match.map(c=>[c.pack_id,c.in_af_catalog]));console.log([j.packs.length,m['llm.stub-echo'],m['vl.demo-pack']].join(' '))})")"
expect_eq "$P27V" "2 true false" "27a 包清单预览缺项（清单/catalog 比对不符）"
# 27b confirmed → applied + 台账落盘 + 重复 noop
A27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\",\"confirmed\":true}")"
A27V="$(printf '%s' "$A27" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log([j.status,j.summary.packs].join(' '))})")"
expect_eq "$A27V" "applied 2" "27b 包清单导入 applied 缺项"
[ -f "$GW_ROOT/data/import_packs.json" ] || fail_exit "27b 包清单台账未落盘"
N27="$(curl -sf -X POST "http://127.0.0.1:$GW_PORT/admin/import/apply" \
  -H 'Content-Type: application/json' -d "{\"source_path\":\"$IFROOT\",\"domain\":\"packs\",\"confirmed\":true}" | json_field status)"
expect_eq "$N27" "noop" "27c 同指纹重复包清单导入应 noop"
pass "27 已装能力包清单导入域（预览/catalog 比对/applied 台账/noop 幂等）"

