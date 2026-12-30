#!/usr/bin/env bash
# R4c-b 静态门（设计 §3 入口矩阵）：生产模块 allow_reclaim 零字面
# （可执行与注释均不留——verifier 通过路径是唯一回收面，无 seam 旁路）。
set -u
cd "$(dirname "$0")/.."
hits=$(grep -rn "allow_reclaim" packages/product/gateway/atlasfabric_gateway/ 2>/dev/null | wc -l)
if [ "$hits" -ne 0 ]; then
  echo "FAIL: allow_reclaim 字面残留 ${hits} 处（生产模块零字面门）" >&2
  grep -rn "allow_reclaim" packages/product/gateway/atlasfabric_gateway/ >&2
  exit 1
fi
echo "OK: 生产模块 allow_reclaim 零字面"
