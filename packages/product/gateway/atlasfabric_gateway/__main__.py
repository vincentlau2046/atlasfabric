# 网关进程入口（实施计划 Task 3）：--root/--host/--port；退出码 3=端口占用 4=单写锁占用。
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path


def _bootstrap_vendor() -> None:
    """块7 O1（D1 裁决）：随包纯 Python 依赖树引导——_vendor 先于环境包仅当
    环境无 httpx 时注入（环境已装则用环境，避免版本漂移双源）。"""
    try:
        import httpx  # noqa: F401
    except ImportError:
        _vendor = Path(__file__).resolve().parent / "_vendor"
        if _vendor.is_dir():
            sys.path.insert(0, str(_vendor))


_bootstrap_vendor()

from . import __version__, config, connect, engine_presets, locking, scene_ops, server, upgrade_discovery, win_platform  # noqa: E402
from . import tray_helper, tray_linux  # noqa: E402


# ---------- 块12 O6 S1：桌面托盘伴侣 CLI 三入口 ----------

def _resolve_gateway_port(root: Path, explicit: int | None) -> int:
    """tray/open 共用端口缺省解析：显式 --port > root 运行态（gateway.lock
    pid 存活）> 缺省端口（与 connect 同参，单一事实源 connect.DEFAULT_PORT）。"""
    return explicit or connect.read_running_port(root) or connect.DEFAULT_PORT


def _cmd_open(argv: list[str], root: Path) -> int:
    """`atlasfabric open`（块12 O6 S1）：默认浏览器打开控制台。

    控制台 URL = http://127.0.0.1:<port>/（网关根路径伺服 index.html）；
    --port 显式参数优先，缺省读 root 运行态端口（gateway.lock 存活）、未运行
    回落缺省端口（与 connect 同参）。webbrowser.open 失败 → fail-visible
    打印 URL（退出码 1，不炸——用户可手动访问）。"""
    parser = argparse.ArgumentParser(
        prog="atlasfabric open",
        description="在默认浏览器打开 AtlasFabric 控制台"
                    "（http://127.0.0.1:<port>/）")
    parser.add_argument("--port", type=int, default=None,
                        help="网关端口（缺省：运行态端口 > %d）"
                             % connect.DEFAULT_PORT)
    a = parser.parse_args(argv)
    port = _resolve_gateway_port(root, a.port)
    url = f"http://127.0.0.1:{port}/"
    detail = ""
    try:
        opened = webbrowser.open(url)
    except Exception as exc:  # noqa: BLE001 — 平台浏览器启动异常形态各异，统一 fail-visible
        opened, detail = False, str(exc)
    if not opened:
        print(json.dumps({"error": "browser_open_failed", "url": url,
                          "detail": detail or "请手动访问上述 URL"},
                         ensure_ascii=False), flush=True)
        return 1
    print(json.dumps({"ok": True, "url": url}, ensure_ascii=False), flush=True)
    return 0


def _cmd_tray(argv: list[str], root: Path) -> int:
    """`atlasfabric tray`（块12 O6 S1）：独立托盘伴侣入口。

    分派与无头静默跳过（R-O6-2）；后端选择归一 tray_helper.run（S3）：
    helper 在场 = JSON 行协议循环（darwin Swift / linux libgio C 同协议），
    缺席 = linux gdbus 骨架回退（S2）/ darwin 等降级 no-op 不炸（R-O6-5/
    N-O6-4 条件 4）。独立 tray = 只读控制权分型（R-O6-3/A08 红线：不控制
    非自有网关）；`start --tray` 自有子网关全控形态经 --parent-pid 透传
    （随网关生灭）。"""
    parser = argparse.ArgumentParser(
        prog="atlasfabric tray",
        description="独立系统托盘伴侣（linux SNI 骨架 / darwin 助手协议；"
                    "linux 无图形环境静默跳过，darwin 不按 DISPLAY 判无头）")
    parser.add_argument("--port", type=int, default=None,
                        help="网关端口（缺省：运行态端口 > %d）"
                             % connect.DEFAULT_PORT)
    parser.add_argument("--parent-pid", type=int, default=None,
                        help="`start --tray` 传入的父网关 pid"
                             "（父进程消失即退出，随网关生灭）")
    a = parser.parse_args(argv)
    if sys.platform == "win32":
        # Phase 7 WIN2：Windows 托盘适配归 WIN4，禁止拉起未适配的 Unix 辅助程序
        print(json.dumps({
            "ok": True,
            "available": False,
            "detail": "Windows 当前版本（WIN2）系统托盘能力暂不可用（将在 WIN4 交付原生托盘）；不影响网关运行",
        }, ensure_ascii=False), flush=True)
        return 0
    if tray_linux.is_headless(os.environ):
        return 0  # R-O6-2：无头环境静默跳过（exit 0、零输出、不炸）
    port = _resolve_gateway_port(root, a.port)
    # S3 后端选择归一 tray_helper.run：helper 在场 → JSON 行协议循环
    # （darwin Swift / linux libgio C 同协议）；缺席 → linux gdbus 骨架
    # 回退（S2 语义）/ darwin 等降级 no-op（R-O6-5/N-O6-4 条件 4）。
    # Bug C 修正（M1 真机 0.1.24 实证）：动作体接线——handler 闭包绑定
    # 已解析 port / parent_pid（此前两形态均未传 handler，菜单动作静默
    # no-op、「点击零响应」不可诊断）。
    return tray_helper.run(root=root, port=port, parent_pid=a.parent_pid,
                           handler=_make_tray_handlers(root, port=port,
                                                       parent_pid=a.parent_pid))


def _make_tray_handlers(root: Path, port: int,
                        parent_pid: int | None) -> dict:
    """托盘动作体（Bug C 修正批次）：dispatch_action 以 fn() 零参回调。

    - open_webui / copy_api_base：只读对（R-O6-3 两形态皆合法）——URL 口径
      与 `open` 命令同源（网关根路径伺服控制台）；API 基址 = OpenAI 兼容
      面 http://127.0.0.1:<port>/v1；剪贴板件 darwin=pbcopy /
      wayland=wl-copy / X11=xclip（缺席异常经 dispatch fail-visible）。
    - stop_gateway：owned 专属——SIGTERM 自有子网关（父进程），托盘随后
      随网关生灭自退；独立 tray 菜单本不含此项（A08），handler 侧再防御
      parent_pid=None 即 no-op。
    - start/restart_gateway：与「随网关生灭」存在设计张力（父死托盘即退：
      start 不可达；restart 需停-起-重锚）——另账设计；未接线动作经
      dispatch_action stderr 提示（fail-visible，不再是静默 no-op）。
    """
    def open_webui() -> None:
        url = f"http://127.0.0.1:{port}/"
        if not webbrowser.open(url):
            print(f"tray: 浏览器打开失败——请手动访问 {url}",
                  file=sys.stderr, flush=True)

    def copy_api_base() -> None:
        url = f"http://127.0.0.1:{port}/v1"
        if sys.platform == "darwin":
            candidates = [["pbcopy"]]
        elif os.environ.get("WAYLAND_DISPLAY"):
            candidates = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
        else:
            candidates = [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["wl-copy"]]
        last_err: Exception | None = None
        for argv in candidates:
            try:
                subprocess.run(argv, input=url.encode("utf-8"), check=True, timeout=5)
                return
            except FileNotFoundError as exc:
                last_err = exc
                continue
        if last_err is not None:
            raise last_err

    def stop_gateway() -> None:
        if parent_pid is None:
            return
        # PID 复用防御（评审 MINOR）：父死后 ≤1 节拍窗口内，kill 前经 ps
        # 探针核目标仍为本网关命令行；目标换壳/探测失败 → 保守不杀
        # （托盘自身随网关生灭自退兜底，无误杀面）。
        try:
            probe = subprocess.run(["ps", "-p", str(parent_pid), "-o", "args="],
                                   capture_output=True, timeout=5)
            if "atlasfabric_gateway" not in probe.stdout.decode(
                    "utf-8", errors="replace"):
                return
        except Exception:  # noqa: BLE001 — 探测面防御：保守不杀
            return
        os.kill(parent_pid, signal.SIGTERM)

    return {"open_webui": open_webui, "copy_api_base": copy_api_base,
            "stop_gateway": stop_gateway}


def _spawn_tray_companion(root: Path, port: int) -> None:
    """`start --tray`（块12 O6 S1）：网关起后 spawn 托盘子进程，随网关生灭
    （子进程携 --parent-pid，父进程消失即退出）。spawn 失败仅记日志不炸网关
    （R-O6-2）；无头环境由托盘子进程自检静默跳过。子进程 stdout 隔离
    （托盘零 stdout 输出），stderr 继承（fail-visible 提示可达启动终端）。
    Windows WIN2：托盘适配归 WIN4，明确报告不可用且绝不拉起 Unix 辅助程序。"""
    if sys.platform == "win32":
        print(json.dumps({
            "warn": "tray_unavailable_on_windows",
            "detail": "Windows 当前版本（WIN2）系统托盘暂不可用（将在 WIN4 提供原生托盘）；跳过托盘伴侣启动",
        }, ensure_ascii=False), flush=True)
        return
    argv = [sys.executable, "-m", "atlasfabric_gateway", "tray",
            "--root", str(root), "--port", str(port),
            "--parent-pid", str(os.getpid())]
    try:
        subprocess.Popen(argv, stdout=subprocess.DEVNULL)
    except OSError as exc:
        print(json.dumps({"warn": "tray_spawn_failed", "detail": str(exc)},
                         ensure_ascii=False), flush=True)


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


# ---------- 终审 I16（计划 §A3 用户第三批裁决补充）：config 子命令组 ----------

# CLI 配置文档自足（"经 atlasfabric config --help 可查"）：四域字段要点、
# 写语义与退出码在此即可离线查得；仓内 docs/architecture/config-reference.md
# 为扩展版（源码仓内随版本演进）。
_CONFIG_HELP_EPILOG = """\
配置四域（config/*.json，0600；secrets/ 明文 0600、目录 0700）：
  profiles.json   {pid: {kind: cloud|engine, models: [...], credential_ref: ref|null,
                    ingress: {openai: bool, anthropic: bool}, enabled: bool,
                    source: builtin|if-import|user, note: str}}
                  profiles 不含凭据值（credential_ref 是 secrets/ 引用名）。
  bindings.json   {pid: {openai_base_url: url, anthropic_base_url: url|null,
                    host_scope: this-host}}   pid 与 profiles 一一对应。
  keys.json       {revision, keys: [{id, name, key|key_digest, enabled, created_at}]}
                  写路径只收 payload 形（key 值），存储形值外移 secrets/keys/<id>。
  health.json     {interval_s: int>=5}   上游健康探测间隔。
写语义：profiles/bindings/keys 全量 CAS（expected_revision 不符 → 409）；
  凭据明文只经 secrets/ 槽位（write-only，读取仅进程内）。
对比：config diff            本机 vs 当前版本 schema/模板（升级漂移，exit 1=有漂移）
      config diff --against 他端导出.json   跨端对比（同上退出码）
      config export [--out F]  跨端脱敏导出（profiles 明文 / bindings 形状 /
                               secrets 指纹 sha256[:16]；密钥值不出境）
扩展版参考（字段表/迁移/回滚）：源码仓 docs/architecture/config-reference.md
"""


def _extract_root(argv: list[str]) -> tuple[Path | None, list[str]]:
    """从 argv 提取 --root R（config 子命令组的根解析；其余参数原样返回）。"""
    rest: list[str] = []
    root: str | None = None
    i = 0
    while i < len(argv):
        if argv[i] == "--root" and i + 1 < len(argv):
            root = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    return (Path(root) if root else None), rest


def _cmd_config(argv: list[str], root: Path) -> int:
    """`atlasfabric config` 子命令组（终审 I16）：export / diff。

    只读对比工具：export 产出跨端脱敏导出（profiles 明文可携、bindings 只出
    形状、keys/secrets 只出截断指纹）；diff 缺省做本机 vs 当前 schema/模板的
    升级漂移检查，--against 对比他端导出。退出码：0=无漂移/一致，1=有漂移/
    有差异，2=用法/IO 错误。"""
    from . import config_diff

    parser = argparse.ArgumentParser(
        prog="atlasfabric config",
        description="AtlasFabric 配置对比工具（脱敏导出 + 两级对比）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_CONFIG_HELP_EPILOG)
    sub = parser.add_subparsers(dest="sub", required=True)
    pe = sub.add_parser(
        "export", help="跨端脱敏导出（profiles 明文 / bindings 形状 / secrets 指纹）")
    pe.add_argument("--out", default=None, metavar="FILE",
                    help="写入文件（0600；缺省打印 stdout）")
    pd = sub.add_parser(
        "diff", help="配置对比：缺省=本机 vs 当前 schema/模板；--against=对比他端导出")
    pd.add_argument("--against", default=None, metavar="EXPORT_JSON",
                    help="他端 `config export` 产出的脱敏导出文件")
    a = parser.parse_args(argv)

    if a.sub == "export":
        text = json.dumps(config_diff.redacted_export(root),
                          ensure_ascii=False, indent=2)
        if a.out:
            # 自动评审 #8：O_NOFOLLOW 拒绝符号链接（写穿目标 = 破坏无关文件）；
            # fchmod 恒定 0600（O_CREAT 权限位只作用新建，已存在文件不收敛）。
            try:
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(a.out, flags, 0o600)
                if hasattr(os, "fchmod"):
                    os.fchmod(fd, 0o600)
            except OSError as exc:
                print(json.dumps({"error": "out_unwritable", "detail": str(exc)}),
                      flush=True)
                return 2
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            if sys.platform == "win32":
                win_platform.restrict_path_acl(a.out)
            print(json.dumps({"ok": True, "out": str(a.out)}), flush=True)
        else:
            print(text, flush=True)
        return 0

    if a.against:
        try:
            other = json.loads(Path(a.against).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"error": "against_unreadable", "detail": str(exc)}),
                  flush=True)
            return 2
        differences = config_diff.diff_export(
            config_diff.redacted_export(root), other)
        print(json.dumps({"ok": not differences, "differences": differences},
                         ensure_ascii=False, indent=2), flush=True)
        return 1 if differences else 0

    drift, info = config_diff.schema_drift(root)
    print(json.dumps({"ok": not drift, "drift": drift, "info": info},
                     ensure_ascii=False, indent=2), flush=True)
    return 1 if drift else 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:]) if argv is None else list(argv)
    if argv and argv[0] == "_win_ctl":
        return win_platform.cmd_win_ctl(argv[1:])
    if argv and argv[0] == "config":
        # 终审 I16：config 子命令组在通用解析前分派（自带子解析器与 --root）
        root_arg, rest = _extract_root(argv[1:])
        return _cmd_config(rest, config.resolve_root(root_arg, os.environ))
    if argv and argv[0] == "connect":
        # 块8 O2 S4：只读 connect 接入片段（自带子解析器与 --root）——
        # 零写盘纯 stdout（D3④：绝不越界写 ~/.atlasfabric 之外的宿主文件）。
        root_arg, rest = _extract_root(argv[1:])
        return connect.cmd_connect(rest, config.resolve_root(root_arg, os.environ))
    if argv and argv[0] == "open":
        # 块12 O6 S1：默认浏览器打开控制台（自带 --root/--port 同参）。
        root_arg, rest = _extract_root(argv[1:])
        return _cmd_open(rest, config.resolve_root(root_arg, os.environ))
    if argv and argv[0] == "tray":
        # 块12 O6 S1：独立托盘伴侣（无头静默跳过；S2 落 gdbus 驱动实现）。
        root_arg, rest = _extract_root(argv[1:])
        return _cmd_tray(rest, config.resolve_root(root_arg, os.environ))
    if argv and argv[0] == "preset":
        # 0.1.79：AtlasInfer 分模型全长上下文典配 CLI（list/show/plan/validate/render/import/switch/save/delete）
        root_arg, rest = _extract_root(argv[1:])
        return engine_presets.cmd_preset(rest, config.resolve_root(root_arg, os.environ))
    if argv and argv[0] == "scene":
        # 0.1.79：AtlasInfer 场景一键启停、原子切换与异步任务查询 CLI（list/status/start/stop/switch/job）
        root_arg, rest = _extract_root(argv[1:])
        return scene_ops.cmd_scene(rest, config.resolve_root(root_arg, os.environ))
    parser = argparse.ArgumentParser(prog="atlasfabric-gateway")
    parser.add_argument("command", nargs="?", choices=("init", "start"),
                        default=None,
                        help="init：生成零起点配置脚手架后退出；"
                             "start：启动网关（与缺省无命令同义）"
                             "（缺省启动网关）")
    parser.add_argument("--tray", action="store_true",
                        help="网关起后 spawn 托盘伴侣子进程（随网关生灭；"
                             "spawn 失败仅记日志不炸网关）")
    parser.add_argument("--root", default=None, help="数据根目录（默认 ~/.atlasfabric）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=connect.DEFAULT_PORT)
    parser.add_argument("--console", default=None,
                        help="控制台 index.html 路径（launcher 按包根显式传入；缺省从网关包位置派生）")
    parser.add_argument("--proxy-mode", default=None,
                        help="Phase 6 N1：覆盖全局代理模式（direct|environment|manual）")
    parser.add_argument("--generation-id", default="",
                        help="Phase 7：当前激活运行时代标识（由 launcher 注入）")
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

    # Mac 验收 F1（0.1.6 隐式建根语义）：锁文件父目录必须先在——init 路径同序
    # （_ensure_layout 先于 acquire）；迁移仍归持锁 load_root（评审 #10 TOCTOU
    # 理由不变，锁外只建空骨架不触碰 config 域文件）。
    config._ensure_layout(root)
    try:
        lock = locking.acquire(root, args.port, generation_id=args.generation_id)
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

    packaged = bool(os.environ.get("ATLASFABRIC_PACKAGE_MANIFEST"))
    release_cache = upgrade_discovery.ReleaseCache(
        cache_path=root / ".upgrade-release.json" if packaged else None)
    try:
        srv = server.make_server(root, args.host, args.port, lock.token, None,
                                 console_path=Path(args.console) if args.console else None,
                                 release_cache=release_cache,
                                 proxy_mode=args.proxy_mode)
    except OSError as exc:
        locking.release(lock)
        print(json.dumps({"error": "port_unavailable", "detail": str(exc)}), flush=True)
        return 3

    # Phase 7 WIN2：Windows 启用同用户受保护本机命名管道控制面（status/drain/shutdown）
    win_pipe_srv = None
    if sys.platform == "win32":
        import secrets as _secrets
        control_token = _secrets.token_hex(32)
        inst_id = lock.instance_id or _secrets.token_hex(12)
        gen_id = args.generation_id or ""
        started_at_iso = config.now_iso()

        def _win_control_handler(action: str, req: dict) -> dict:
            if action == "status":
                return {
                    "state": "draining" if srv.is_draining() else "running",
                    "draining": srv.is_draining(),
                    "in_flight": srv.in_flight_count(),
                    "pid": lock.pid,
                    "creation_time": lock.identity.get("creation_time", 0),
                    "sid": lock.identity.get("sid", ""),
                    "exe_path": lock.identity.get("exe_path", ""),
                    "root": lock.identity.get("root", win_platform.normalize_root_identity(root)),
                    "version": __version__,
                    "generation_id": gen_id,
                    "instance_id": inst_id,
                    "port": args.port,
                    "started_at": started_at_iso,
                }
            if action == "drain":
                srv.begin_drain()
                wait_ms = max(0, min(5000, int(req.get("wait_ms", 0) or 0)))
                drained = srv.wait_drained(wait_ms / 1000.0) if wait_ms > 0 else (srv.in_flight_count() == 0)
                return {
                    "draining": True,
                    "in_flight": srv.in_flight_count(),
                    "drained": drained,
                    "instance_id": inst_id,
                    "pid": lock.pid,
                }
            if action == "shutdown":
                srv.begin_drain()
                drain_s = max(0.0, min(30.0, float(req.get("drain_timeout_s", 5.0))))

                def _do_shutdown():
                    srv.wait_drained(drain_s)
                    srv.shutdown()

                threading.Thread(target=_do_shutdown, name="win-graceful-shutdown", daemon=True).start()
                return {
                    "shutting_down": True,
                    "draining": True,
                    "in_flight": srv.in_flight_count(),
                    "instance_id": inst_id,
                    "pid": lock.pid,
                }
            raise ValueError(f"unsupported action: {action}")

        try:
            win_pipe_srv = win_platform.WinControlPipeServer(
                root=root,
                control_token=control_token,
                instance_id=inst_id,
                generation_id=gen_id,
                handler=_win_control_handler,
            )
            win_pipe_srv.start()
            win_platform.write_control_token_file(root, {
                "protocol_version": win_platform.PROTOCOL_VERSION,
                "control_token": control_token,
                "pipe_name": win_pipe_srv.pipe_path,
                "instance_id": inst_id,
                "generation_id": gen_id,
                "pid": lock.pid,
                "creation_time": lock.identity.get("creation_time", 0),
                "sid": lock.identity.get("sid", ""),
                "exe_path": lock.identity.get("exe_path", ""),
                "root": lock.identity.get("root", win_platform.normalize_root_identity(root)),
                "port": args.port,
                "version": __version__,
                "started_at": started_at_iso,
            })
        except Exception as exc:  # noqa: BLE001
            if win_pipe_srv is not None:
                win_pipe_srv.stop()
            srv.server_close()
            locking.release(lock)
            print(json.dumps({"error": "control_pipe_failed", "detail": str(exc)}), flush=True)
            return 1

    # 块12 O6 S1：--tray 旗标——网关端口绑定成功后 spawn 托盘伴侣
    # （子进程自检无头静默跳过；spawn 失败仅记日志不炸网关，R-O6-2）。
    if args.tray:
        _spawn_tray_companion(root, args.port)

    def _shutdown(signum, frame):
        srv.begin_drain()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown)
    if hasattr(signal, "SIGINT"):
        signal.signal(signal.SIGINT, _shutdown)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _shutdown)

    print(json.dumps({"ok": True, "version": __version__, "root": str(root),
                      "host": args.host, "port": args.port}), flush=True)
    stop_release_checks = threading.Event()

    def check_releases():
        release_cache.refresh(startup=True)
        while not stop_release_checks.wait(60):
            release_cache.refresh()

    if packaged:
        threading.Thread(target=check_releases, name="upgrade-discovery", daemon=True).start()
    try:
        srv.serve_forever()
    finally:
        stop_release_checks.set()
        if win_pipe_srv is not None:
            win_pipe_srv.stop()
            win_platform.remove_control_token_file(root, lock.instance_id)
        srv.server_close()
        locking.release(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
