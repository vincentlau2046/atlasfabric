#!/usr/bin/env bash
# R4c-b 静态门（设计 §3 入口矩阵）：生产模块 allow_reclaim 零字面
# （可执行与注释均不留——verifier 通过路径是唯一回收面，无 seam 旁路）。
# 扫描⑤（8205808144）：grep 退出码显式区分——1=无匹配（过），>1=扫描
# 错误（门红），不得以 wc 计数吞扫描错误。
set -u
cd "$(dirname "$0")/.."
grep -rn "allow_reclaim" packages/product/gateway/atlasfabric_gateway/ 2>/dev/null
rc=$?
if [ "$rc" -eq 0 ]; then
  echo "FAIL: allow_reclaim 字面残留（生产模块零字面门）" >&2
  exit 1
fi
if [ "$rc" -gt 1 ]; then
  echo "FAIL: 静态扫描错误 rc=$rc（不得静默通过）" >&2
  exit 2
fi
echo "OK: 生产模块 allow_reclaim 零字面"
