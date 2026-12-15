#!/usr/bin/env bash
# Q13 T1（0.1.34 #142 D1/D2）+ Q04 T6（#147 D6）：发布四态探针——发布主责端
# 三验工具化。判据与 publish.yml 的 #134 复核同源同文（CI 侧管 workflow，本件
# 管验收端侧）：
#   ①元数据在册（npm view time/attestations）→ ②制品可取（tarball HTTP 200）
#   → ③散列一致（sha256==--sha256 给定值；不一致即停，重试无意义）
#   → ④安装成功（**start-then-check**：隔离 prefix 装机→起服健康就绪→doctor
#     marker==VERSION→净停；--skip-install 可跳）。
# D6 增：②制品直链超窗 → **npm pack 旁路自动核验**（registry API 面恒可用；
# 散列仍比对门槛值；PASS 记「直链/旁路」形态字样——CDN 直链滞后三例常态
# 0.1.33 60min+/0.1.34 15min+/0.1.35 45min+，台账口径防漂移收编③）。
# 未知状态=只重查+有界退避（D2：15min 起步=四样本校准）；超时留诊断与最后状态。
#
# 用法：release-probe.sh <version> [--sha256 HEX] [--timeout SEC] [--step SEC]
#                        [--skip-install] [--registry URL]
# 退出码：0=四态齐；1=超窗（未知状态，附诊断）；2=散列不符（确定性错误）；
#         3=用法错误。
# 平台注意：散列用 sha256sum，缺席回退 shasum -a 256（darwin；stat_mode 教训
# 同族——能力探测分支，不假设 GNU）。
set -u

usage() { echo "usage: release-probe.sh <version> [--sha256 HEX] [--timeout SEC] [--step SEC] [--skip-install] [--registry URL]" >&2; exit 3; }

[ "$#" -ge 1 ] || usage
VERSION="$1"; shift
SHA=""
TIMEOUT="${RELEASE_PROBE_TIMEOUT:-900}"
STEP="${RELEASE_PROBE_STEP:-30}"
SKIP_INSTALL=0
REGISTRY="https://registry.npmjs.org"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --sha256) SHA="${2:-}"; shift 2 ;;
    --timeout) TIMEOUT="${2:-}"; shift 2 ;;
    --step) STEP="${2:-}"; shift 2 ;;
    --skip-install) SKIP_INSTALL=1; shift ;;
    --registry) REGISTRY="${2:-}"; shift 2 ;;
    *) usage ;;
  esac
done
case "$VERSION" in ''|*[!0-9A-Za-z.\-]*) echo "FATAL: version 形态非法: ${VERSION}" >&2; exit 3;; esac

hash_file() { # 跨平台散列（darwin 无 sha256sum）
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

SCOPE="@atlaswork%2fatlasfabric"
PKG="@atlaswork/atlasfabric"
TARBALL_URL="$REGISTRY/$PKG/-/$PKG-$VERSION.tgz"
DEADLINE=$((SECONDS + TIMEOUT))
GOT_META=false; META_NOTE="从未取得 packument"
GOT_ART=0; FORM=""; GOT_HASH=""; ART_NOTE="从未请求制品"
TRIES=0
TMP="$(mktemp -d)"
IPREFIX="$(mktemp -d)"
cleanup() { rm -rf "$TMP" "$IPREFIX"; }
trap cleanup EXIT

# ---- ④安装成功（start-then-check）：装机→起服健康就绪→doctor marker→净停 ----
run_install_check() {
  local CLI="$IPREFIX/node_modules/@atlaswork/atlasfabric/bin/atlasfabric.cjs"
  local APROOT="$IPREFIX/afroot"
  local APORT
  APORT="$(node -e 'const s=require("net").createServer();s.listen(0,"127.0.0.1",()=>{console.log(s.address().port);s.close()})')"
  if ! npm install --prefix "$IPREFIX" "$TMP/atlasfabric.tgz" --registry="$REGISTRY" \
       --no-fund --no-audit >/dev/null 2>&1; then
    echo "④安装失败（npm install，第 ${TRIES} 试）" >&2
    return 1
  fi
  # start 自带健康就绪门（/healthz 轮询 ≤15s）——exit 0=起服健康
  if ! node "$CLI" start --root "$APROOT" --port "$APORT" >/dev/null 2>&1; then
    echo "④起服失败（start-then-check，第 ${TRIES} 试）" >&2
    return 1
  fi
  local marker
  marker="$(node "$CLI" doctor --root "$APROOT" 2>/dev/null \
            | grep -o '"runtime_marker_version": "[^"]*"' | cut -d'"' -f4)"
  local ok=1
  [ "$marker" = "$VERSION" ] || ok=0
  node "$CLI" stop --root "$APROOT" >/dev/null 2>&1 || ok=0
  if [ "$ok" = "1" ]; then
    echo "④安装成功（start-then-check：起服就绪+marker=${marker}+净停 ok）"
    return 0
  fi
  echo "④核验未过（marker=${marker:-none} 期望 ${VERSION}，第 ${TRIES} 试）" >&2
  return 1
}

# ---- ①②③：元数据→制品直链→散列（有界退避窗） ----
while [ "$SECONDS" -lt "$DEADLINE" ]; do
  TRIES=$((TRIES + 1))
  # ①元数据在册（写路径权威证据=time 表+attestations 双件套——tarball 在而
  # attestations 缺=provenance 读滞后，继续等非落账，C1 单列桩；#134 第七例同族）
  META="$(npm view "$PKG@$VERSION" dist.tarball dist.attestations.url --json --registry="$REGISTRY" 2>/dev/null || true)"
  if [ -n "$META" ] && printf '%s' "$META" | grep -q 'tarball'; then
    if printf '%s' "$META" | grep -q 'attestations'; then
      GOT_META=true; META_NOTE="在册（第 ${TRIES} 试）"
      # ②制品可取=**传输完成**（curl exit 0）而非「见到 200 头」——200 头后
      # 挂起的传输（d1 景1 实证）exit 28/56 且 -w 仍印 200，入账即假绿。
      CODE="$(curl -sfL --max-time 60 -o "$TMP/direct.tgz" -w '%{http_code}' "$TARBALL_URL" 2>/dev/null)"
      CURL_RC=$?   # 传输退出码（28=超时/56=reset…）；本探针仅 set -u，直取无碍
      [ -n "$CODE" ] || CODE=curl-err
      ART_NOTE="末次 HTTP=${CODE}（传输rc=${CURL_RC}，第 ${TRIES} 试）"
      if [ "$CODE" = "200" ] && [ "$CURL_RC" -eq 0 ]; then
        # ③散列一致（不符即停——确定性错误，重试无意义）
        GOT_HASH="$(hash_file "$TMP/direct.tgz")"
        if [ -n "$SHA" ] && [ "$GOT_HASH" != "$SHA" ]; then
          echo "HASH-MISMATCH: 本地=${GOT_HASH} 期望=${SHA}（确定性错误，勿重试勿重发）" >&2
          exit 2
        fi
        GOT_ART=1; FORM="直链"
        mv "$TMP/direct.tgz" "$TMP/atlasfabric.tgz"
        break
      fi
    else
      META_NOTE="tarball 在册而 attestations 缺（provenance 读滞后——继续等，第 $TRIES 试）"
    fi
  fi
  sleep "$STEP"
done

# ---- D6 旁路：直链超窗且元数据在册 → npm pack 走 registry API 面（一次） ----
if [ "$GOT_ART" != "1" ] && [ "$GOT_META" = "true" ] && [ -n "$SHA" ]; then
  echo "制品直链超窗（${ART_NOTE}）——D6 旁路：npm pack 走 registry API 面" >&2
  if npm pack "$PKG@$VERSION" --registry="$REGISTRY" --pack-destination "$TMP" >/dev/null 2>&1 \
     && [ -f "$TMP/atlaswork-atlasfabric-$VERSION.tgz" ]; then
    mv "$TMP/atlaswork-atlasfabric-$VERSION.tgz" "$TMP/atlasfabric.tgz"
    GOT_HASH="$(hash_file "$TMP/atlasfabric.tgz")"
    if [ "$GOT_HASH" != "$SHA" ]; then
      echo "HASH-MISMATCH（旁路）: 本地=${GOT_HASH} 期望=${SHA}（确定性错误，勿重试勿重发）" >&2
      exit 2
    fi
    GOT_ART=1; FORM="旁路"
    ART_NOTE="${ART_NOTE}；旁路核验通过（registry API 面）"
  else
    ART_NOTE="${ART_NOTE}；旁路亦未取得（npm pack 失败）"
  fi
fi

if [ "$GOT_ART" != "1" ]; then
  # 超窗：未知状态——最后状态+诊断（勿据此重发 publish：#134 第七例判据）
  echo "RELEASE-PROBE TIMEOUT(${TIMEOUT}s）：未知状态——最后状态如下" >&2
  echo "  元数据: $META_NOTE" >&2
  echo "  制品:   $ART_NOTE" >&2
  echo "  尝试:   $TRIES 次；散列门槛: ${SHA:-未给定}" >&2
  echo "  处置:   本地 npm view/curl 复核后再判；勿重发（409/散列碰撞风险）" >&2
  exit 1
fi

echo "①元数据在册（${META_NOTE}） ②制品可取（${FORM}；${ART_NOTE}） ③散列一致（${GOT_HASH}）"
if [ "$SKIP_INSTALL" = "1" ]; then
  echo "前三态齐（${FORM} 形态；--skip-install 跳过④）"
  echo "RELEASE-PROBE PASS: ${VERSION} 前三态齐（${FORM}）"
  exit 0
fi

# ---- ④有界重试（装机/起服/核验——直链与旁路同走 start-then-check） ----
I_TRIES=0
while [ "$I_TRIES" -lt 3 ]; do
  I_TRIES=$((I_TRIES + 1))
  TRIES=$((TRIES + 1))
  if run_install_check; then
    echo "RELEASE-PROBE PASS: ${VERSION} 四态齐（②形态=${FORM}）"
    exit 0
  fi
  sleep "$STEP"
done
echo "RELEASE-PROBE FAIL: ${VERSION} ④安装核验 3 试未过（②形态=${FORM}；①②③已齐）" >&2
exit 1
