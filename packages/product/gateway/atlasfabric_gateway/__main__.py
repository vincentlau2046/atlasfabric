# 网关进程入口（实施计划 Task 3）：--root/--host/--port；退出码 3=端口占用 4=单写锁占用。
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
from pathlib import Path

from . import __version__, config, locking, server


def _is_loopback_host(host: str) -> bool:
    # 终审 C4：ipaddress 语义（startswith("127.") 前缀陷阱已除——
    # "127.0.0.1.evil.com" 之类域名不是回环）
    return server._is_loopback_name(host)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="atlasfabric-gateway")
    parser.add_argument("--root", default=None, help="数据根目录（默认 ~/.atlasfabric）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--console", default=None,
                        help="控制台 index.html 路径（launcher 按包根显式传入；缺省从网关包位置派生）")
    args = parser.parse_args(argv)

    # 0.1.x 本机产品裁定：admin API 无鉴权（回环 + 本机控制台），拒绝非回环绑定。
    if not _is_loopback_host(args.host):
        print(json.dumps({"error": "non_loopback_host",
                          "detail": f"0.1.x 仅支持回环绑定（host={args.host!r} 被拒绝）；admin API 未鉴权，不得暴露到非回环"}),
              flush=True)
        return 2

    root = config.resolve_root(args.root, os.environ)

    try:
        lock = locking.acquire(root, args.port)
    except locking.LockBusy as exc:
        print(json.dumps({"error": "lock_busy", "detail": str(exc)}), flush=True)
        return 4

    # 安全评审 #10：凭据迁移（load_root 内 A1/A2 自动迁移）在独占锁内执行——
    # 并发启动不得锁外改写 config 域；config 坏退出前释放锁。
    try:
        config.load_root(root)
    except config.ConfigError as exc:
        locking.release(lock)
        print(json.dumps({"error": "config_error", "detail": str(exc)}), flush=True)
        return 2

    try:
        srv = server.make_server(root, args.host, args.port, lock.token, None,
                                 console_path=Path(args.console) if args.console else None)
    except OSError as exc:
        locking.release(lock)
        print(json.dumps({"error": "port_unavailable", "detail": str(exc)}), flush=True)
        return 3

    def _shutdown(signum, frame):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(json.dumps({"ok": True, "version": __version__, "root": str(root),
                      "host": args.host, "port": args.port}), flush=True)
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
        locking.release(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
