#!/usr/bin/env bash
# e2e 套件共享库（#121 平台分层实施）。账本=文件制（$T/.ledger/*）——套件在
# 子壳中运行（set -e 隔离），计数经文件过墙，汇总由编排器读回。
# 铁律（#121 §2）：本库与 common/* 禁平台逻辑（CI lint 钉）。步骤编号与
# pass/fail 文案格式与单体时代保持（外部对账口径不变）。

LEDGER_DIR="$T/.ledger"
mkdir -p "$LEDGER_DIR"
touch "$LEDGER_DIR/pass" "$LEDGER_DIR/fail"

pass() { echo "PASS: $*"; echo "$*" >> "$LEDGER_DIR/pass"; }
fail() { echo "FAIL: $*" >&2; printf '%s|%s\n' "$CURRENT_SUITE" "$*" >> "$LEDGER_DIR/fail"; }
# fail_exit：记录失败并中止当前套件（子壳内 source 顶层 return=逐出 source；
# 编排器按子壳 rc 记套件 FAIL——fail 已落账，编排器不重复计）。
fail_exit() { fail "$*"; return 1; }
fatal_exit() { echo "FATAL: $*" >&2; exit 2; }
skip_platform() { echo "SKIP(platform): $*" >> "$LEDGER_DIR/skip"; echo "SKIP(platform): $*"; }
expect_eq() { [ "$1" = "$2" ] || fail_exit "$3（期望 [$2] 实得 [$1]）"; }

# ---- 跨套件共享常量（原单体全局；子壳模型下入库下发）----
AUTH="Authorization: Bearer sk-e2e-local-0000000000000000"
export AUTH

PACKS_JQ() { node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(($1)(j))})"; }

# ---- helpers（单体时代原样，双端可用）----
sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# stat_mode FILE —— 权限位输出（与 GNU `stat -c '%a'` 同形：600/755/2755…）。
# #124 D1（Mac 复验）：common 层原用 GNU-only `stat -c`，darwin 必挂。分支用
# **能力探测**而非 uname——本库禁平台逻辑（CI lint 钉，#121 铁律）；BSD stat
# 认 `-f '%p'`（全模八进制），GNU stat 认 `-c '%a'`（原生权限位）。
stat_mode() {
  local m
  if m="$(stat -f '%p' "$1" 2>/dev/null)"; then
    printf '%o\n' $(( 0$m & 07777 ))  # BSD 全模八进制 → 权限位（0600→600）
  else
    stat -c '%a' "$1"
  fi
}

json_field() { # json_field <field> —— stdin JSON
  node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j[process.argv[1]])})" "$1"
}

af_put() { # af_put <profiles|bindings> <bodyfile> —— PUT 配置分片（整份替换）
  curl -sf -X PUT "http://127.0.0.1:$GW_PORT/admin/$1" -H 'Content-Type: application/json' -d @"$2" >/dev/null
}
seed_secret() { # seed_secret <id> <value> —— secrets/upstreams/<id>（0600）
  mkdir -p "$GW_ROOT/secrets/upstreams"
  printf '%s' "$2" > "$GW_ROOT/secrets/upstreams/$1"
  chmod 600 "$GW_ROOT/secrets/upstreams/$1"
}
