#!/usr/bin/env bash
# Q13 T1（0.1.34 #142 D1/D2）：发布四态探针——发布主责端三验工具化。
# 判据与 publish.yml 的 #134 复核同源同文（CI 侧管 workflow，本件管验收端侧）：
#   ①元数据在册（npm view time/attestations）→ ②制品可取（tarball HTTP 200）
#   → ③散列一致（sha256==--sha256 给定值；不一致即停，重试无意义）
#   → ④安装成功（隔离 prefix 装机+doctor --post-upgrade；--skip-install 可跳）。
# 未知状态=只重查+有界退避（D2：15min 起步=四样本校准 0.1.30 ~10min/0.1.31
# ~8min/0.1.32 即出/0.1.33 Mac 端即出）；超时留诊断与最后状态。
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
GOT_ART=0; ART_NOTE="从未请求制品"
TRIES=0
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

while [ "$SECONDS" -lt "$DEADLINE" ]; do
  TRIES=$((TRIES + 1))
  # ①元数据在册（写路径权威证据=time 表+attestations 双件套——tarball 在而
  # attestations 缺=provenance 读滞后，继续等非落账，C1 单列桩；#134 第七例同族）
  META="$(npm view "$PKG@$VERSION" dist.tarball dist.attestations.url --json --registry="$REGISTRY" 2>/dev/null || true)"
  if [ -n "$META" ] && printf '%s' "$META" | grep -q 'tarball'; then
    if printf '%s' "$META" | grep -q 'attestations'; then
      GOT_META=true; META_NOTE="在册（第 ${TRIES} 试）"
      # ②制品可取
      # 注意：-f 下 HTTP 错误态也会经 -w 打印码再以非零退出——码与失败分开取，防拼接
    # 双坑注记：①-f 下 HTTP 错误态也经 -w 先印码再非零退出（防拼接）；
    # ②制品可取=**传输完成**（curl exit 0）而非「见到 200 头」——200 头后挂起
    # 的传输（d1 景1 实证）exit 28/56 且 -w 仍印 200，入账即假绿。
    CODE="$(curl -sfL --max-time 60 -o "$TMP" -w '%{http_code}' "$TARBALL_URL" 2>/dev/null)"
    CURL_RC=$?   # 传输退出码（28=超时/56=reset…）；本探针仅 set -u，直取无碍
    [ -n "$CODE" ] || CODE=curl-err
      ART_NOTE="末次 HTTP=${CODE}（传输rc=${CURL_RC}，第 ${TRIES} 试）"
      if [ "$CODE" = "200" ] && [ "$CURL_RC" -eq 0 ]; then
        GOT_ART=1
        # ③散列一致
        GOT="$(hash_file "$TMP")"
        if [ -n "$SHA" ] && [ "$GOT" != "$SHA" ]; then
          echo "HASH-MISMATCH: 本地=${GOT} 期望=${SHA}（确定性错误，勿重试勿重发）" >&2
          exit 2
        fi
        echo "①元数据在册 ②制品可取（${ART_NOTE}） ③散列一致（${GOT}）"
        # ④安装成功（隔离 prefix；散列已验字节装机——更强于 registry 重下）
        if [ "$SKIP_INSTALL" = "1" ]; then
          echo "四态前三齐（--skip-install 跳过④）"
          exit 0
        fi
        IPREFIX="$(mktemp -d)"
        if npm install --prefix "$IPREFIX" "$TMP" --registry="$REGISTRY" --no-fund --no-audit >/dev/null 2>&1 \
           && node "$IPREFIX/node_modules/@atlaswork/atlasfabric/bin/atlasfabric.cjs" doctor \
                --root "$IPREFIX/afroot" | grep -q '"runtime_marker_version": "'"$VERSION"'"'; then
          rm -rf "$IPREFIX"
          echo "④安装成功（doctor runtime_marker_version=${VERSION}）"
          echo "RELEASE-PROBE PASS: ${VERSION} 四态齐"
          exit 0
        fi
        rm -rf "$IPREFIX"
        echo "④安装核验未过（第 ${TRIES} 试）——重试窗内" >&2
      fi
    else
      META_NOTE="tarball 在册而 attestations 缺（provenance 读滞后——继续等，第 $TRIES 试）"
    fi
  fi
  sleep "$STEP"
done

# 超窗：未知状态——最后状态+诊断（勿据此重发 publish：#134 第七例判据）
echo "RELEASE-PROBE TIMEOUT(${TIMEOUT}s）：未知状态——最后状态如下" >&2
echo "  元数据: $META_NOTE" >&2
echo "  制品:   $ART_NOTE" >&2
echo "  尝试:   $TRIES 次；散列门槛: ${SHA:-未给定}" >&2
echo "  处置:   本地 npm view/curl 复核后再判；勿重发（409/散列碰撞风险）" >&2
exit 1
