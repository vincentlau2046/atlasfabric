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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="atlasfabric-gateway")
    parser.add_argument("--root", default=None, help="数据根目录（默认 ~/.atlasfabric）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    args = parser.parse_args(argv)

    root = config.resolve_root(args.root, os.environ)
    try:
        config.load_root(root)
    except config.ConfigError as exc:
        print(json.dumps({"error": "config_error", "detail": str(exc)}), flush=True)
        return 2

    try:
        lock = locking.acquire(root, args.port)
    except locking.LockBusy as exc:
        print(json.dumps({"error": "lock_busy", "detail": str(exc)}), flush=True)
        return 4

    try:
        srv = server.make_server(root, args.host, args.port, lock.token, None)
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
