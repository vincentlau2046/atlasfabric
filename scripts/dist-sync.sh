#!/usr/bin/env bash
# dist-sync.sh — console dist → InferFabric 固定分支幂等 PR（atlasfabric-plan v1.1 §5.2）
#
# 用法：先构建（npm run build），再从 atlasfabric 仓根执行：
#   bash scripts/dist-sync.sh [InferFabric 本地路径，默认 ../InferFabric]
#
# 规格（§5.2）：
# - 触发源：packages/console 独立 0.1.x 版本行，tag console-vX.Y.Z；
# - 凭证：本地 gh/git 凭证（P0–P2 凭证不出家门；公开仓永不存 InferFabric 写凭证）；
# - 幂等：固定分支 dist-sync/auto force-update 滚动更新，同分支复用同一 PR；
# - 全量替换：先删 InferFabric 侧旧 dist 再放新（无孤儿 chunk）；
# - 版本可见：commit 信息携带 console 版本（与 footer __APP_VERSION__ 同源）。
set -euo pipefail

CONSOLE_VERSION="$(node -p "require('./packages/console/package.json').version")"
DIST_SRC="packages/console/dist"
IFF_REPO_DIR="${1:-../InferFabric}"

[ -f "$DIST_SRC/index.html" ] || { echo "✗ $DIST_SRC/index.html 不存在——先 npm run build" >&2; exit 1; }
[ -d "$IFF_REPO_DIR/.git" ] || { echo "✗ InferFabric 仓不存在：$IFF_REPO_DIR" >&2; exit 1; }

REPO_ROOT="$(pwd)"
cd "$IFF_REPO_DIR"
git fetch origin main --quiet
git checkout -B dist-sync/auto origin/main --quiet

# 全量替换（先删后放）
rm -rf inferfabric/dashboard/dist
mkdir -p inferfabric/dashboard/dist
cp -R "$REPO_ROOT/$DIST_SRC/." inferfabric/dashboard/dist/

git add -A inferfabric/dashboard/dist
if git diff --cached --quiet; then
  echo "• dist 与 main 现状一致，无需同步"
else
  git commit --quiet -m "chore(dist-sync): AtlasFabric console v${CONSOLE_VERSION} dist 全量同步

tag console-v${CONSOLE_VERSION} 触发；dist-sync/auto 固定分支幂等（atlasfabric-plan §5.2）。"
  git push --force origin dist-sync/auto
fi

# PR 幂等：同分支已有 PR 则 force push 已自动更新，否则创建
if gh pr view dist-sync/auto --json state --jq .state 2>/dev/null | grep -q OPEN; then
  echo "✓ dist-sync/auto 既有 PR 已随 push 更新（console v${CONSOLE_VERSION}）"
else
  gh pr create --base main --head dist-sync/auto \
    --title "chore(dist-sync): AtlasFabric console v${CONSOLE_VERSION}" \
    --body "dist-sync 自动 PR（atlasfabric-plan v1.1 §5.2：固定分支幂等、全量替换、凭证不出家门）。

🤖 Generated with [Claude Code](https://claude.com/claude-code)"
  echo "✓ 已开 dist-sync/auto PR（console v${CONSOLE_VERSION}）"
fi
