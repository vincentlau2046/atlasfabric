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


# ---------- Task 8（A3）：init 零起点配置脚手架 ----------

# 模板即字段参考的最小载体（计划 §A3）：包内随附、PUT payload 形态
# （与 _validate_* 同一校验，tests/test_scaffold.py 断言不漂移）。
# 示例条目一律 disabled + 占位端点/合成 key——拷贝即用不会劫持路由，
# 已知占位 key（enabled=false）不构成可用凭据。
_CONFIG_TEMPLATES = Path(__file__).parent / "config_templates"
_CONFIG_FILES = ("profiles.json", "bindings.json", "keys.json", "health.json")


def _cmd_init(root: Path) -> int:
    """零起点路径：从包内模板生成实例配置骨架后退出。

    - 已有任一实例配置即拒绝（exit 5，fail-closed 不覆盖——init 不碰既有值）；
    - 0.1.7 旧 upstreams.json 存在即拒绝（legacy_store_present）：迁移见
      profiles+bindings 已齐即 no-op（视为回滚材料），脚手架先于迁移就位会
      让首启迁移静默跳过——正确顺序是先启动网关完成持锁迁移（原文件自动
      改 .bak），迁移后 init 已无必要；
    - 与网关启动同锁（gateway.lock）复检 + 生成：并发启动窗口内不与迁移交错
      （锁被持 exit 4，与网关锁冲突同码）；
    - 文件 0600、secrets 0700（与运行期写路径同规）；不触发迁移（归首启）；
    - 逐文件 O_EXCL 原子写 + 解析自检（模板损坏即失败，不留半份脚手架信任）。"""
    present = [n for n in _CONFIG_FILES if (root / "config" / n).exists()]
    if present:
        print(json.dumps({"error": "config_exists", "present": present}), flush=True)
        return 5
    if config.upstreams_path(root).exists():
        # 快速路径免锁：常规情形读检查即可；持锁复检只关 TOCTOU 竞态
        print(json.dumps({"error": "legacy_store_present",
                          "detail": "检测到 0.1.7 旧 upstreams.json：先启动网关完成持锁"
                                    "自动迁移（原文件改 .bak 保留），迁移后 init 已无必要"}), flush=True)
        return 5
    config._ensure_layout(root)
    try:
        lock = locking.acquire(root, 0)  # port 0：init 不伺服，仅占互斥
    except locking.LockBusy as exc:
        print(json.dumps({"error": "lock_busy", "detail": str(exc)}), flush=True)
        return 4
    try:
        # 持锁复检：检查与生成之间网关可能已在迁移/写配置
        present = [n for n in _CONFIG_FILES if (root / "config" / n).exists()]
        if present:
            print(json.dumps({"error": "config_exists", "present": present}), flush=True)
            return 5
        if config.upstreams_path(root).exists():
            print(json.dumps({"error": "legacy_store_present",
                              "detail": "检测到 0.1.7 旧 upstreams.json：先启动网关完成持锁"
                                        "自动迁移（原文件改 .bak 保留），迁移后 init 已无必要"}), flush=True)
            return 5
        created: list[str] = []
        for name in _CONFIG_FILES:
            payload = (_CONFIG_TEMPLATES / name).read_bytes()
            json.loads(payload.decode("utf-8"))  # 模板解析自检：损坏模板 fail-closed
            dst = root / "config" / name
            try:
                fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                print(json.dumps({"error": "config_exists",
                                  "present": [n for n in _CONFIG_FILES
                                              if (root / "config" / n).exists()]}), flush=True)
                return 5
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(payload)
                    f.flush()
                    os.fsync(f.fileno())
            except BaseException:
                dst.unlink(missing_ok=True)
                raise
            created.append(name)
        print(json.dumps({"ok": True, "root": str(root), "created": created}), flush=True)
        return 0
    finally:
        locking.release(lock)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="atlasfabric-gateway")
    parser.add_argument("command", nargs="?", choices=("init",), default=None,
                        help="init：生成零起点配置脚手架后退出（缺省启动网关）")
    parser.add_argument("--root", default=None, help="数据根目录（默认 ~/.atlasfabric）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--console", default=None,
                        help="控制台 index.html 路径（launcher 按包根显式传入；缺省从网关包位置派生）")
    args = parser.parse_args(argv)

    if args.command == "init":
        # init 不绑定端口：回环校验只约束网关伺服，脚手架在任意 root 上合法。
        return _cmd_init(config.resolve_root(args.root, os.environ))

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
