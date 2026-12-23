# 28. 升级演练（0.1.8 ③）：旧 schema 库替换现库 → 重启 → 启动钩子整代备份 + 迁移
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
python3 - "$GW_ROOT" <<'PY'
import os, sqlite3, sys
db = sys.argv[1] + "/data/requests.db"
for suffix in ("", "-wal", "-shm"):
    p = db + suffix
    if os.path.exists(p):
        os.remove(p)
con = sqlite3.connect(db)
con.execute("CREATE TABLE requests (ts TEXT, route TEXT, model TEXT, upstream TEXT,"
            " status INTEGER, duration_ms INTEGER, request_bytes INTEGER,"
            " response_bytes INTEGER, error TEXT)")
con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z','/v1/chat',"
            "'if-model-a','u-a',200,10,10,10,NULL)")
con.execute("PRAGMA user_version = 0")
con.commit()
con.close()
PY
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "28 旧库重启健康检查失败"
[ "$(ls "$GW_ROOT/data/backups" 2>/dev/null | wc -l | tr -d ' ')" = "1" ] || fail_exit "28 备份应恰好一代"
S28="$(python3 - "$GW_ROOT" <<'PY'
import sqlite3, sys
root = sys.argv[1]
import glob
bdir = glob.glob(root + "/data/backups/*")[0]
con = sqlite3.connect(bdir + "/data/requests.db")
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
con = sqlite3.connect(root + "/data/requests.db")
v = con.execute("PRAGMA user_version").fetchone()[0]
rows = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
print(n, v, rows)
PY
)"
expect_eq "$S28" "1 8 1" "28 备份保留旧形态（1 行）/ 现库迁移 v8（块4 T5 pool_summary 列 + 块10 O4 S6 provider 归属列 + 0.1.41 T3 direction 列 + 0.1.57 C1 request_attempts 计量明细表）/ 原行保留"
pass "28 升级演练（启动钩子整代备份 + schema 迁移 + 原行保留）"

# 28b 回滚演练（终审 C1）：打包态 vendored python + vendored gateway 调
# upgrade.restore_data_root 整代回退 → 重启 → 再备份一代 + 再迁移。
# N1（Mac 评审）：运行时目录按平台推导（构建含 darwin-arm64 / linux-x64 双平台）
RT_DIR="$(ls -d "$GW_ROOT"/runtime/atlasfabric-runtime-* 2>/dev/null | head -1)"
[ -n "$RT_DIR" ] || fail_exit "28b 打包运行时目录缺失"
GW_PY="$RT_DIR/python/bin/python3.11"
[ -x "$GW_PY" ] || fail_exit "28b 打包运行时 python 缺失"
GW_PKG_DIR="$(dirname "$(dirname "$(readlink -f "$T/prefix/bin/atlasfabric")")")"
GW_GATEWAY="$GW_PKG_DIR/vendor/$(basename "$RT_DIR")/gateway"
[ -d "$GW_GATEWAY/atlasfabric_gateway" ] || fail_exit "28b 打包 gateway 包缺失"
BK28B="$(ls -d "$GW_ROOT"/data/backups/* | head -1)"

"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
# 漂移注入：备份代缺席的成员（packs-state）后写出来 + 陈旧 sidecar——restore 必须清除
printf '{"packs":{}}' > "$GW_ROOT/data/packs-state.json"
printf 'stale' > "$GW_ROOT/data/requests.db-wal"
R28B="$("$GW_PY" - "$GW_ROOT" "$BK28B" "$GW_GATEWAY" <<'PY'
import hashlib, json, sqlite3, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from atlasfabric_gateway import upgrade

root, backup = Path(sys.argv[1]), Path(sys.argv[2])
upgrade.restore_data_root(root, backup)

h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
db = root / "data" / "requests.db"
assert not Path(str(db) + "-wal").exists(), "restore 后残留 -wal"
assert not Path(str(db) + "-shm").exists(), "restore 后残留 -shm"
manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))["members"]
for rel, present in manifest.items():
    if present:
        assert (root / rel).is_file(), f"在册成员缺失: {rel}"
        assert h(root / rel) == h(backup / rel), f"回填字节不符: {rel}"
    else:
        assert not (root / rel).exists(), f"缺席成员未被清除: {rel}"
con = sqlite3.connect(db)
v = con.execute("PRAGMA user_version").fetchone()[0]
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
assert (v, n) == (0, 1), f"回退库形态不符: user_version={v} rows={n}"
print("restore-ok")
PY
)" || true
[ "$R28B" = "restore-ok" ] || fail_exit "28b restore 整代回退不符（见上方 traceback）"

"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "28b 回退后重启健康检查失败"
[ "$(ls "$GW_ROOT/data/backups" | grep -c '^pre-upgrade')" = "2" ] || fail_exit "28b 回退后应再备份一代（共 2 代 pre-upgrade；pre-restore 域为 0.1.31 D3 快照另计）"
S28B="$(python3 - "$GW_ROOT" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1] + "/data/requests.db")
v = con.execute("PRAGMA user_version").fetchone()[0]
n = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
con.close()
print(v, n)
PY
)"
expect_eq "$S28B" "8 1" "28b 回退后重启应再迁移 v8（…+ 0.1.57 C1 request_attempts 计量明细表）且原行保留"
pass "28b 回滚演练（打包态 restore_data_root 整代对账 + 重启再迁移）"

# 29. 块2 版本同步与编辑安全（0.1.12）：双编辑者代契约 + 外部坏候选门禁 +
#     重启重取基线。版本源 = GET /admin/config/version（块1 T4/T8）。
VER_JSON="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version")"
echo "$VER_JSON" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);const ks=Object.keys(j).sort();const want=JSON.stringify(['config_version','instance','integrity','revisions']);if(JSON.stringify(ks)!==want)process.exit(1);if(/sk-/.test(s))process.exit(2);})"
[ $? -eq 0 ] || fail_exit "29a version 端点字段白名单/无秘密不符"
INST_A="$(echo "$VER_JSON" | json_field instance)"
TOK_A="$(echo "$VER_JSON" | json_field config_version)"
pass "29a version 端点形状（四字段白名单 / 无秘密）"

# 29b 双编辑者：B 读一代做草稿 → A 先提交（代前移）→ B 旧 expected 提交 409
#     携 current（B 页「只提示冲突、保留草稿」的服务端契约面）
P_BODY_B="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles")"
P_REV_B="$(echo "$P_BODY_B" | json_field revision)"
echo "$P_BODY_B" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);j.profiles.u1.note='b-draft';require('fs').writeFileSync('$T/p29b-draft.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
echo "$P_BODY_B" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);j.profiles.u1.note='a-committed';require('fs').writeFileSync('$T/p29a-commit.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29a-commit.json" >/dev/null || fail_exit "29b A 提交失败"
CODE_409="$(curl -s -o "$T/p29b-resp.json" -w '%{http_code}' -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29b-draft.json")"
expect_eq "$CODE_409" "409" "29b B 旧代提交期望 409"
node -e "const j=require('$T/p29b-resp.json');if(j.error!=='revision_conflict'||typeof j.current_revision!=='number')process.exit(1)" || fail_exit "29b 409 回执缺 current_revision"
pass "29b 双编辑者同代竞争（A 成功 / B 旧代 409 零写入携 current）"

# 29c 外部坏候选：直改 profiles.json（内容变 revision 不变）→ integrity
#     external_unversioned → 同代提交该域重建基线 → ok（T8 门禁的制品级回路）
python3 - "$GW_ROOT" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]) / "config" / "profiles.json"
d = json.loads(p.read_text(encoding="utf-8"))
d["profiles"]["u1"]["note"] = "hand-edited-no-rev"
p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
PY
INTEG="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).integrity.profiles)})")"
expect_eq "$INTEG" "external_unversioned" "29c 坏候选应诊断为 external_unversioned"
P_NOW="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/profiles")"
echo "$P_NOW" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);require('fs').writeFileSync('$T/p29c-repair.json',JSON.stringify({expected_revision:j.revision,profiles:j.profiles}));})"
curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/profiles" -H 'Content-Type: application/json' -d @"$T/p29c-repair.json" >/dev/null || fail_exit "29c 同代修复提交失败"
INTEG2="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version" | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{console.log(JSON.parse(s).integrity.profiles)})")"
expect_eq "$INTEG2" "ok" "29c 同代重建基线后应恢复 ok"
pass "29c 外部坏候选诊断 + 同代修复（integrity 回路）"

# 29d 重启重取基线：实例更换（不比较单调数字——T4-a）
"$T/prefix/bin/atlasfabric" stop --root "$GW_ROOT" >/dev/null
"$T/prefix/bin/atlasfabric" start --port $GW_PORT --root "$GW_ROOT" >/dev/null
curl -sf "http://127.0.0.1:$GW_PORT/healthz" | grep -q '"ok": true' || fail_exit "29d 重启健康检查失败"
VER_D="$(curl -sf "http://127.0.0.1:$GW_PORT/admin/config/version")"
INST_D="$(echo "$VER_D" | json_field instance)"
TOK_D="$(echo "$VER_D" | json_field config_version)"
[ "$INST_D" != "$INST_A" ] || fail_exit "29d 重启后实例应更换（客户端按实例+版本重取基线）"
[ "$TOK_D" != "$TOK_A" ] || fail_exit "29d 重启后代令牌应更换"
pass "29d 重启重取基线（实例更换 / 令牌更换）"

# ── 块4 独立模型池（0.1.15：步 30）──
