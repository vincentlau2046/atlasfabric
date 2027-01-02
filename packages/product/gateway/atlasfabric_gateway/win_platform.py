# Phase 7 WIN2：Windows 平台原语层（纯标准库 + ctypes Win32 API，零第三方扩展）。
# 覆盖：
#   1. 规范化 root / 当前用户 SID / OS 命名互斥体与命名管道名派生；
#   2. 受限进程句柄探测（OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) +
#      GetExitCodeProcess + GetProcessTimes + QueryFullProcessImageNameW + TokenUser SID）；
#      ERROR_ACCESS_DENIED 恒为 unknown，严禁当死进程处理或误杀；
#   3. 句柄身份复核后受控终止（terminate_verified_process：持同一句柄二次核验
#      pid/creation_time/sid/exe_path 全部匹配才 TerminateProcess）；
#   4. Windows ACL 收紧（D:P 禁继承，仅当前用户 SID + SYSTEM）与既有根只读审计；
#   5. 同用户受保护本机命名管道控制面（status/drain/shutdown，PIPE_REJECT_REMOTE_CLIENTS +
#      DACL + ImpersonateNamedPipeClient 校验调用者 SID + 64 KiB 帧上限分配前拒收 +
#      单次 challenge/HMAC 防重放）。
from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

IS_WINDOWS = sys.platform == "win32"

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 65536  # 64 KiB 帧上限（分配前拒绝）
CHALLENGE_TTL_S = 15.0
MAX_USED_CHALLENGES = 1024
ALLOWED_ACTIONS = frozenset({"status", "drain", "shutdown"})

# 允许出现在受保护根 ACL 中的合法受托 SID（不含 Users/Everyone/Authenticated Users/其他账户）
_ALLOWED_SYSTEM_SIDS = frozenset({
    "S-1-5-18",        # NT AUTHORITY\SYSTEM
    "S-1-5-32-544",    # BUILTIN\Administrators
})


class WinPlatformError(Exception):
    """Windows 平台原语层错误。"""


class MutexBusy(WinPlatformError):
    """同 SID/root 的操作系统互斥体已被占用或访问受拒。"""


class PipeProtocolError(WinPlatformError):
    """命名管道控制面协议、认证或帧错误。"""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


# ---------- 规范身份与对象命名（跨平台纯函数，便于全平台单测） ----------

def normalize_root_identity(root: Path | str) -> str:
    """规范化数据根身份（去除符号链接/相对段/大小写别名，防止双别名接管同一根）。"""
    p = Path(root)
    try:
        resolved = os.path.realpath(str(p))
    except OSError:
        resolved = os.path.abspath(str(p))
    if resolved.startswith("\\\\?\\UNC\\"):
        resolved = "\\\\" + resolved[8:]
    elif resolved.startswith("\\\\?\\"):
        resolved = resolved[4:]
    norm = os.path.normpath(resolved)
    if IS_WINDOWS:
        # Windows 盘符与路径默认大小写不敏感；统一小写并去除尾随分隔符（根目录 C:\ 除外）
        norm = norm.lower()
        if len(norm) > 3:
            norm = norm.rstrip("\\/")
    else:
        if len(norm) > 1:
            norm = norm.rstrip("/")
    return norm


def normalize_exe_path(exe_path: str | None) -> str:
    if not exe_path:
        return ""
    s = str(exe_path).strip()
    if s.startswith("\\\\?\\"):
        s = s[4:]
    s = os.path.normpath(s)
    return s.lower() if IS_WINDOWS else s


def sid_hash(sid: str) -> str:
    return hashlib.sha256(str(sid).strip().upper().encode("utf-8")).hexdigest()[:16]


def root_hash(root: Path | str) -> str:
    return hashlib.sha256(normalize_root_identity(root).encode("utf-8")).hexdigest()[:16]


def mutex_name(sid: str, root: Path | str) -> str:
    return f"Local\\AtlasFabric-gw-{sid_hash(sid)}-{root_hash(root)}"


def pipe_name(sid: str, root: Path | str) -> str:
    return f"\\\\.\\pipe\\atlasfabric-gw-{sid_hash(sid)}-{root_hash(root)}"


def control_token_path(root: Path | str) -> Path:
    return Path(root) / "control.token"


def normalize_creation_time(val: Any) -> str:
    """将 Win32 64 位 FILETIME 规范化为无损十进制字符串（避免 JS IEEE-754 53 位截断）。"""
    if isinstance(val, bool) or val is None:
        return ""
    if isinstance(val, int):
        return str(val) if val > 0 else ""
    if isinstance(val, str):
        s = val.strip()
        if s.isdigit() and int(s) > 0:
            return str(int(s))
    return ""


def identity_matches(observed: dict[str, Any], expected: dict[str, Any]) -> tuple[bool, str]:
    """严格比对观测进程身份与预期身份（pid + creation_time + sid + exe_path）。"""
    if not isinstance(observed, dict) or not isinstance(expected, dict):
        return False, "invalid_identity_record"
    if observed.get("state") != "alive":
        return False, f"process_not_alive:{observed.get('state', 'unknown')}"
    try:
        obs_pid = int(observed.get("pid", 0))
        exp_pid = int(expected.get("pid", 0))
    except (TypeError, ValueError):
        return False, "invalid_pid"
    if obs_pid <= 0 or obs_pid != exp_pid:
        return False, "pid_mismatch"

    exp_ct = normalize_creation_time(expected.get("creation_time"))
    obs_ct = normalize_creation_time(observed.get("creation_time"))
    if not exp_ct:
        return False, "missing_expected_creation_time"
    if not obs_ct:
        return False, "missing_observed_creation_time"
    if obs_ct != exp_ct:
        return False, "creation_time_mismatch"

    exp_sid = str(expected.get("sid") or "").strip().upper()
    obs_sid = str(observed.get("sid") or "").strip().upper()
    if not exp_sid or not obs_sid:
        return False, "missing_sid"
    if obs_sid != exp_sid:
        return False, "sid_mismatch"

    exp_exe = normalize_exe_path(expected.get("exe_path"))
    obs_exe = normalize_exe_path(observed.get("exe_path"))
    if not exp_exe or not obs_exe:
        return False, "missing_exe_path"
    if obs_exe != exp_exe:
        return False, "exe_path_mismatch"

    return True, "match"


def compute_control_mac(
    control_token: str,
    *,
    challenge: str,
    request_id: str,
    action: str,
    target_instance: str,
    target_generation: str,
) -> str:
    msg = "|".join([
        str(PROTOCOL_VERSION),
        str(challenge),
        str(request_id),
        str(action),
        str(target_instance),
        str(target_generation),
    ]).encode("utf-8")
    return hmac.new(control_token.encode("utf-8"), msg, hashlib.sha256).hexdigest()


# ---------- 控制面协议引擎（独立于 Win32 I/O，支持全平台完备单测） ----------

class ControlProtocolEngine:
    """命名管道控制面状态机：单次挑战、防重放、SID/HMAC/实例/代次核验与动作分派。"""

    def __init__(
        self,
        *,
        control_token: str,
        expected_sid: str,
        instance_id: str,
        generation_id: str,
        handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        clock: Callable[[], float] | None = None,
    ):
        self._token = str(control_token)
        self._expected_sid = str(expected_sid).strip().upper()
        self._instance_id = str(instance_id)
        self._generation_id = str(generation_id)
        self._handler = handler
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._used_challenges: OrderedDict[str, float] = OrderedDict()

    def issue_challenge(self) -> dict[str, Any]:
        ch = secrets.token_hex(16)
        now = self._clock()
        return {
            "protocol_version": PROTOCOL_VERSION,
            "challenge": ch,
            "issued_at": now,
            "instance_id": self._instance_id,
            "generation_id": self._generation_id,
        }

    def check_frame_length(self, length: int) -> None:
        """在分配负载缓冲区之前强制拦截空帧与超长帧（> 64 KiB）。"""
        if not isinstance(length, int) or length <= 0:
            raise PipeProtocolError("invalid_frame_length", "帧长度必须大于 0")
        if length > MAX_FRAME_BYTES:
            raise PipeProtocolError(
                "frame_too_large",
                f"帧长度 {length} 超过安全上限 {MAX_FRAME_BYTES} 字节",
            )

    def handle_request(
        self,
        *,
        caller_sid: str | None,
        issued_challenge: str,
        issued_at: float,
        raw_payload: bytes,
    ) -> dict[str, Any]:
        if len(raw_payload) > MAX_FRAME_BYTES:
            return {"ok": False, "error": "frame_too_large", "detail": "请求超过 64 KiB 上限"}

        c_sid = str(caller_sid or "").strip().upper()
        if not c_sid or c_sid != self._expected_sid:
            return {"ok": False, "error": "caller_sid_mismatch", "detail": "拒绝异用户或未知身份连接"}

        try:
            req = json.loads(raw_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"ok": False, "error": "invalid_json", "detail": "控制请求不是合法 JSON"}
        if not isinstance(req, dict):
            return {"ok": False, "error": "invalid_request", "detail": "请求体必须是对象"}

        if req.get("protocol_version") != PROTOCOL_VERSION:
            return {
                "ok": False,
                "error": "unsupported_protocol",
                "detail": f"不支持的协议版本：{req.get('protocol_version')!r}",
            }

        req_ch = str(req.get("challenge") or "")
        now = self._clock()
        with self._lock:
            if req_ch in self._used_challenges:
                return {"ok": False, "error": "replay_detected", "detail": "挑战值已消费，拒绝重放"}
            if not req_ch or not hmac.compare_digest(req_ch, issued_challenge):
                return {"ok": False, "error": "challenge_mismatch", "detail": "挑战值不匹配"}
            if (now - issued_at) > CHALLENGE_TTL_S:
                return {"ok": False, "error": "challenge_expired", "detail": "挑战已过期"}
            self._used_challenges[req_ch] = now
            while len(self._used_challenges) > MAX_USED_CHALLENGES:
                self._used_challenges.popitem(last=False)

        action = str(req.get("action") or "")
        if action not in ALLOWED_ACTIONS:
            return {"ok": False, "error": "unknown_action", "detail": f"未知动作：{action!r}"}

        request_id = str(req.get("request_id") or "")
        if not request_id or len(request_id) > 128:
            return {"ok": False, "error": "invalid_request_id", "detail": "缺少或非法 request_id"}

        target_instance = str(req.get("target_instance") or "")
        target_generation = str(req.get("target_generation") or "")
        mac = str(req.get("mac") or "")
        expected_mac = compute_control_mac(
            self._token,
            challenge=req_ch,
            request_id=request_id,
            action=action,
            target_instance=target_instance,
            target_generation=target_generation,
        )
        if not mac or not hmac.compare_digest(mac, expected_mac):
            return {"ok": False, "error": "auth_failed", "detail": "控制令牌签名核验失败"}

        if action in ("drain", "shutdown"):
            if not target_instance or not hmac.compare_digest(target_instance, self._instance_id):
                return {"ok": False, "error": "instance_mismatch", "detail": "目标实例标识不匹配"}
            if self._generation_id and target_generation and not hmac.compare_digest(target_generation, self._generation_id):
                return {"ok": False, "error": "generation_mismatch", "detail": "目标运行时代不匹配"}
        else:
            if target_instance and not hmac.compare_digest(target_instance, self._instance_id):
                return {"ok": False, "error": "instance_mismatch", "detail": "目标实例标识不匹配"}

        try:
            result = self._handler(action, req)
        except Exception as exc:  # noqa: BLE001 — 控制面返回结构化错误，不崩管道线程
            return {"ok": False, "error": "handler_error", "detail": str(exc)}
        return {"ok": True, "protocol_version": PROTOCOL_VERSION, **result}


# ---------- Win32 ctypes 原生绑定（仅在 sys.platform == "win32" 激活） ----------

if IS_WINDOWS:
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _PROCESS_TERMINATE = 0x0001
    _SYNCHRONIZE = 0x00100000
    _STILL_ACTIVE = 259
    _TOKEN_QUERY = 0x0008
    _TOKEN_USER = 1
    _SDDL_REVISION_1 = 1
    _SE_FILE_OBJECT = 1
    _DACL_SECURITY_INFORMATION = 0x00000004
    _PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000

    _ERROR_ACCESS_DENIED = 5
    _ERROR_INVALID_PARAMETER = 87
    _ERROR_INSUFFICIENT_BUFFER = 122
    _ERROR_BROKEN_PIPE = 109
    _ERROR_PIPE_BUSY = 231
    _ERROR_NO_DATA = 232
    _ERROR_PIPE_CONNECTED = 535
    _ERROR_IO_PENDING = 997

    _WAIT_OBJECT_0 = 0x00000000
    _WAIT_ABANDONED = 0x00000080
    _WAIT_TIMEOUT = 0x00000102

    _PIPE_ACCESS_DUPLEX = 0x00000003
    _FILE_FLAG_OVERLAPPED = 0x40000000
    _FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
    _PIPE_TYPE_BYTE = 0x00000000
    _PIPE_READMODE_BYTE = 0x00000000
    _PIPE_WAIT = 0x00000000
    _PIPE_REJECT_REMOTE_CLIENTS = 0x00000008

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3
    _SECURITY_SQOS_PRESENT = 0x00100000
    _SECURITY_IMPERSONATION = 0x00020000

    _ACL_SIZE_INFORMATION_CLASS = 2
    _ACCESS_ALLOWED_ACE_TYPE = 0

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", wintypes.LPVOID),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    class _SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD)]

    class _TOKEN_USER_STRUCT(ctypes.Structure):
        _fields_ = [("User", _SID_AND_ATTRIBUTES)]

    class _ACL_SIZE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    class _ACE_HEADER(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", ctypes.c_ushort),
        ]

    class _ACCESS_ALLOWED_ACE(ctypes.Structure):
        _fields_ = [
            ("Header", _ACE_HEADER),
            ("Mask", wintypes.DWORD),
            ("SidStart", wintypes.DWORD),
        ]

    # kernel32 prototypes
    _kernel32.GetCurrentProcess.argtypes = []
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentThread.argtypes = []
    _kernel32.GetCurrentThread.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
    ]
    _kernel32.GetProcessTimes.restype = wintypes.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateProcess.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.WaitForMultipleObjects.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    _kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
    _kernel32.CreateMutexW.argtypes = [
        ctypes.POINTER(_SECURITY_ATTRIBUTES),
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    _kernel32.ReleaseMutex.restype = wintypes.BOOL
    _kernel32.CreateEventW.argtypes = [
        ctypes.POINTER(_SECURITY_ATTRIBUTES),
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.ResetEvent.restype = wintypes.BOOL
    _kernel32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_SECURITY_ATTRIBUTES),
    ]
    _kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    _kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
    _kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    _kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    _kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
    _kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_SECURITY_ATTRIBUTES),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _kernel32.WaitNamedPipeW.restype = wintypes.BOOL
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_OVERLAPPED),
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
    ]
    _kernel32.GetOverlappedResult.restype = wintypes.BOOL
    _kernel32.CancelIo.argtypes = [wintypes.HANDLE]
    _kernel32.CancelIo.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    _kernel32.LocalFree.restype = wintypes.HLOCAL

    # advapi32 prototypes
    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.OpenThreadToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.BOOL,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.OpenThreadToken.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = [
        wintypes.LPVOID,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.ULONG),
    ]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorDacl.argtypes = [
        wintypes.LPVOID,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.BOOL),
    ]
    _advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    _advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
    ]
    _advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
    ]
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetAclInformation.argtypes = [
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _advapi32.GetAclInformation.restype = wintypes.BOOL
    _advapi32.GetAce.argtypes = [
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
    ]
    _advapi32.GetAce.restype = wintypes.BOOL
    _advapi32.ImpersonateNamedPipeClient.argtypes = [wintypes.HANDLE]
    _advapi32.ImpersonateNamedPipeClient.restype = wintypes.BOOL
    _advapi32.RevertToSelf.argtypes = []
    _advapi32.RevertToSelf.restype = wintypes.BOOL

    def _sid_ptr_to_string(sid_ptr: int | wintypes.LPVOID) -> str:
        s_ptr = wintypes.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(s_ptr)):
            raise WinPlatformError(f"ConvertSidToStringSidW failed: {ctypes.get_last_error()}")
        try:
            return str(s_ptr.value)
        finally:
            _kernel32.LocalFree(s_ptr)

    def _token_user_sid(h_token: int) -> str:
        needed = wintypes.DWORD(0)
        _advapi32.GetTokenInformation(h_token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if needed.value == 0:
            raise WinPlatformError(f"GetTokenInformation size failed: {ctypes.get_last_error()}")
        buf = ctypes.create_string_buffer(needed.value)
        if not _advapi32.GetTokenInformation(h_token, _TOKEN_USER, buf, needed.value, ctypes.byref(needed)):
            raise WinPlatformError(f"GetTokenInformation failed: {ctypes.get_last_error()}")
        tu = ctypes.cast(buf, ctypes.POINTER(_TOKEN_USER_STRUCT)).contents
        return _sid_ptr_to_string(tu.User.Sid)

    def _sddl_to_sd(sddl: str) -> wintypes.LPVOID:
        sd = wintypes.LPVOID()
        size = wintypes.ULONG(0)
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(sd), ctypes.byref(size)
        ):
            raise WinPlatformError(f"SDDL 转换失败（{ctypes.get_last_error()}）")
        return sd

    def _inspect_open_handle(h_proc: int, pid: int) -> dict[str, Any]:
        exit_code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code)):
            return {"state": "unknown", "reason": f"get_exit_code_err_{ctypes.get_last_error()}", "pid": pid}
        if exit_code.value != _STILL_ACTIVE:
            return {"state": "dead", "reason": "exited", "exit_code": int(exit_code.value), "pid": pid}

        ft_create, ft_exit, ft_kernel, ft_user = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if not _kernel32.GetProcessTimes(
            h_proc,
            ctypes.byref(ft_create),
            ctypes.byref(ft_exit),
            ctypes.byref(ft_kernel),
            ctypes.byref(ft_user),
        ):
            return {"state": "unknown", "reason": f"get_times_err_{ctypes.get_last_error()}", "pid": pid}
        creation_time = str((int(ft_create.dwHighDateTime) << 32) | int(ft_create.dwLowDateTime))

        exe_len = wintypes.DWORD(32768)
        exe_buf = ctypes.create_unicode_buffer(exe_len.value)
        exe_path = ""
        if _kernel32.QueryFullProcessImageNameW(h_proc, 0, exe_buf, ctypes.byref(exe_len)):
            exe_path = normalize_exe_path(exe_buf.value)

        proc_sid: str | None = None
        h_tok = wintypes.HANDLE()
        if _advapi32.OpenProcessToken(h_proc, _TOKEN_QUERY, ctypes.byref(h_tok)):
            try:
                proc_sid = _token_user_sid(h_tok.value)
            except WinPlatformError:
                proc_sid = None
            finally:
                _kernel32.CloseHandle(h_tok)

        return {
            "state": "alive",
            "pid": int(pid),
            "creation_time": creation_time,
            "sid": proc_sid,
            "exe_path": exe_path,
        }

    def _overlapped_read_exact(h_pipe: int, count: int, timeout_ms: int, stop_event: int | None = None) -> bytes:
        chunks = bytearray()
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        ev = _kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise PipeProtocolError("win_event_failed", str(ctypes.get_last_error()))
        try:
            while len(chunks) < count:
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                need = count - len(chunks)
                buf = ctypes.create_string_buffer(need)
                read_n = wintypes.DWORD(0)
                ov = _OVERLAPPED()
                ov.hEvent = ev
                _kernel32.ResetEvent(ev)
                ok = _kernel32.ReadFile(h_pipe, buf, need, ctypes.byref(read_n), ctypes.byref(ov))
                if not ok:
                    err = ctypes.get_last_error()
                    if err == _ERROR_IO_PENDING:
                        handles = (wintypes.HANDLE * (2 if stop_event else 1))(
                            *( (ev, stop_event) if stop_event else (ev,) )
                        )
                        w = _kernel32.WaitForMultipleObjects(len(handles), handles, False, remaining_ms)
                        if w == _WAIT_OBJECT_0:
                            if not _kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(read_n), False):
                                e2 = ctypes.get_last_error()
                                if e2 in (_ERROR_BROKEN_PIPE, _ERROR_NO_DATA):
                                    raise PipeProtocolError("pipe_closed", "对端关闭管道")
                                raise PipeProtocolError("pipe_read_error", f"winerr={e2}")
                        else:
                            _kernel32.CancelIo(h_pipe)
                            if stop_event and w == _WAIT_OBJECT_0 + 1:
                                raise PipeProtocolError("server_stopping", "服务正在停止")
                            raise PipeProtocolError("pipe_timeout", "读取管道超时")
                    elif err in (_ERROR_BROKEN_PIPE, _ERROR_NO_DATA):
                        raise PipeProtocolError("pipe_closed", "对端关闭管道")
                    else:
                        raise PipeProtocolError("pipe_read_error", f"winerr={err}")
                if read_n.value == 0:
                    raise PipeProtocolError("pipe_eof", "管道意外 EOF")
                chunks.extend(buf.raw[: read_n.value])
            return bytes(chunks)
        finally:
            _kernel32.CloseHandle(ev)

    def _overlapped_write_all(h_pipe: int, data: bytes, timeout_ms: int, stop_event: int | None = None) -> None:
        total = len(data)
        sent = 0
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        ev = _kernel32.CreateEventW(None, True, False, None)
        if not ev:
            raise PipeProtocolError("win_event_failed", str(ctypes.get_last_error()))
        try:
            while sent < total:
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                chunk = data[sent:]
                written = wintypes.DWORD(0)
                ov = _OVERLAPPED()
                ov.hEvent = ev
                _kernel32.ResetEvent(ev)
                ok = _kernel32.WriteFile(h_pipe, chunk, len(chunk), ctypes.byref(written), ctypes.byref(ov))
                if not ok:
                    err = ctypes.get_last_error()
                    if err == _ERROR_IO_PENDING:
                        handles = (wintypes.HANDLE * (2 if stop_event else 1))(
                            *( (ev, stop_event) if stop_event else (ev,) )
                        )
                        w = _kernel32.WaitForMultipleObjects(len(handles), handles, False, remaining_ms)
                        if w == _WAIT_OBJECT_0:
                            if not _kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(written), False):
                                raise PipeProtocolError("pipe_write_error", f"winerr={ctypes.get_last_error()}")
                        else:
                            _kernel32.CancelIo(h_pipe)
                            raise PipeProtocolError("pipe_timeout", "写入管道超时")
                    else:
                        raise PipeProtocolError("pipe_write_error", f"winerr={err}")
                sent += written.value
        finally:
            _kernel32.CloseHandle(ev)


# ---------- 公共跨平台门面（Windows 用 Win32 ctypes；非 Windows 保持安全桩供测试） ----------

_CACHED_SID: str | None = None


def get_current_user_sid() -> str:
    global _CACHED_SID
    if _CACHED_SID is not None:
        return _CACHED_SID
    if not IS_WINDOWS:
        _CACHED_SID = f"UID-{os.getuid()}"
        return _CACHED_SID
    h_tok = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(h_tok)):
        raise WinPlatformError(f"OpenProcessToken(current) failed: {ctypes.get_last_error()}")
    try:
        _CACHED_SID = _token_user_sid(h_tok.value)
        return _CACHED_SID
    finally:
        _kernel32.CloseHandle(h_tok)


def inspect_process(pid: int) -> dict[str, Any]:
    """受限句柄进程探测：绝不调用 os.kill(pid, 0)。ERROR_ACCESS_DENIED 恒返回 unknown。"""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return {"state": "dead", "reason": "invalid_pid", "pid": pid}
    if not IS_WINDOWS:
        # 非 Windows 下仅用于跨平台单测辅助
        try:
            os.kill(pid, 0)
            return {"state": "alive", "pid": pid, "creation_time": "", "sid": get_current_user_sid(), "exe_path": ""}
        except ProcessLookupError:
            return {"state": "dead", "reason": "esrch", "pid": pid}
        except PermissionError:
            return {"state": "unknown", "reason": "access_denied", "pid": pid}
        except OSError as exc:
            return {"state": "unknown", "reason": f"oserror_{exc.errno}", "pid": pid}

    h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        err = ctypes.get_last_error()
        if err == _ERROR_ACCESS_DENIED:
            return {"state": "unknown", "reason": "access_denied", "pid": pid}
        if err == _ERROR_INVALID_PARAMETER:
            return {"state": "dead", "reason": "not_found", "pid": pid}
        return {"state": "unknown", "reason": f"winerr_{err}", "pid": pid}
    try:
        return _inspect_open_handle(h_proc, pid)
    finally:
        _kernel32.CloseHandle(h_proc)


def current_process_identity(
    root: Path | str,
    *,
    instance_id: str = "",
    generation_id: str = "",
) -> dict[str, Any]:
    info = inspect_process(os.getpid())
    return {
        "pid": os.getpid(),
        "creation_time": normalize_creation_time(info.get("creation_time")),
        "sid": info.get("sid") or get_current_user_sid(),
        "exe_path": info.get("exe_path") or normalize_exe_path(sys.executable),
        "root": normalize_root_identity(root),
        "instance_id": instance_id,
        "generation_id": generation_id,
    }


def terminate_verified_process(
    pid: int,
    expected: dict[str, Any],
    *,
    exit_code: int = 1,
    wait_ms: int = 5000,
    inspector: Callable[[int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """持同一句柄二次核验全部身份字段（pid/creation_time/sid/exe_path）后才受控终止。
    无法证明归属或访问受拒时一律拒绝并保留现场。"""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return {"ok": False, "code": "invalid_pid", "terminated": False}
    if not IS_WINDOWS:
        # 非 Windows 单测路径（注入 inspector）
        obs = (inspector or inspect_process)(pid)
        if obs.get("state") == "dead":
            return {"ok": True, "code": "already_exited", "terminated": False}
        if obs.get("state") != "alive":
            return {"ok": False, "code": obs.get("reason") or "unknown_state", "terminated": False}
        ok, reason = identity_matches(obs, expected)
        if not ok:
            return {"ok": False, "code": "identity_mismatch", "detail": reason, "terminated": False}
        return {"ok": True, "code": "verified_dry", "terminated": False}

    h_proc = _kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_TERMINATE | _SYNCHRONIZE,
        False,
        pid,
    )
    if not h_proc:
        err = ctypes.get_last_error()
        if err == _ERROR_INVALID_PARAMETER:
            return {"ok": True, "code": "already_exited", "terminated": False}
        if err == _ERROR_ACCESS_DENIED:
            return {"ok": False, "code": "access_denied", "terminated": False}
        return {"ok": False, "code": f"open_failed_{err}", "terminated": False}
    try:
        obs = _inspect_open_handle(h_proc, pid)
        if obs.get("state") == "dead":
            return {"ok": True, "code": "already_exited", "terminated": False}
        if obs.get("state") != "alive":
            return {"ok": False, "code": obs.get("reason") or "unknown_state", "terminated": False}
        ok, reason = identity_matches(obs, expected)
        if not ok:
            return {
                "ok": False,
                "code": "identity_mismatch",
                "detail": reason,
                "observed": obs,
                "terminated": False,
            }
        if not _kernel32.TerminateProcess(h_proc, exit_code):
            err = ctypes.get_last_error()
            obs_after = _inspect_open_handle(h_proc, pid)
            if obs_after.get("state") == "dead":
                return {"ok": True, "code": "already_exited", "terminated": False}
            return {"ok": False, "code": f"terminate_failed_{err}", "terminated": False}
        w = _kernel32.WaitForSingleObject(h_proc, max(500, int(wait_ms)))
        return {
            "ok": w == _WAIT_OBJECT_0,
            "code": "terminated" if w == _WAIT_OBJECT_0 else "terminate_wait_timeout",
            "terminated": True,
        }
    finally:
        _kernel32.CloseHandle(h_proc)


@dataclass
class WinMutexHandle:
    name: str
    handle: int


def acquire_os_mutex(root: Path | str, sid: str | None = None) -> WinMutexHandle | None:
    """获取按当前用户 SID + 规范 root 隔离的 Win32 命名互斥体（仅 Windows）。"""
    if not IS_WINDOWS:
        return None
    user_sid = sid or get_current_user_sid()
    m_name = mutex_name(user_sid, root)
    sddl = f"D:P(A;;GA;;;{user_sid})"
    sd = _sddl_to_sd(sddl)
    try:
        sa = _SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(_SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = sd
        sa.bInheritHandle = False
        h = _kernel32.CreateMutexW(ctypes.byref(sa), False, m_name)
        if not h:
            err = ctypes.get_last_error()
            if err == _ERROR_ACCESS_DENIED:
                raise MutexBusy(f"互斥体访问受拒（{m_name}）")
            raise WinPlatformError(f"CreateMutexW 失败（winerr={err}）")
        w = _kernel32.WaitForSingleObject(h, 0)
        if w in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            return WinMutexHandle(name=m_name, handle=h)
        _kernel32.CloseHandle(h)
        if w == _WAIT_TIMEOUT:
            raise MutexBusy(f"已有同数据根实例持有操作系统互斥体（{m_name}）")
        raise WinPlatformError(f"WaitForSingleObject(mutex) 异常（code={w}）")
    finally:
        _kernel32.LocalFree(sd)


def release_os_mutex(mutex: WinMutexHandle | None) -> None:
    if not IS_WINDOWS or mutex is None:
        return
    try:
        _kernel32.ReleaseMutex(mutex.handle)
    finally:
        _kernel32.CloseHandle(mutex.handle)


# ---------- Windows ACL 收紧与审计 ----------

def restrict_path_acl(path: Path | str, sid: str | None = None) -> bool:
    """将新建文件/目录的 Windows DACL 收紧为当前用户 SID + SYSTEM 独占（禁用继承）。"""
    if not IS_WINDOWS:
        return False
    p = Path(path)
    if not p.exists():
        return False
    user_sid = sid or get_current_user_sid()
    # 对目录附 (OI)(CI) 继承标志，对文件无继承标志；D:P 禁用上级继承，阻断其他普通账户访问
    ace_flags = "OICI" if p.is_dir() else ""
    sddl = f"D:P(A;{ace_flags};FA;;;{user_sid})(A;{ace_flags};FA;;;SY)"
    sd = _sddl_to_sd(sddl)
    try:
        dacl_present = wintypes.BOOL(False)
        p_dacl = wintypes.LPVOID()
        dacl_defaulted = wintypes.BOOL(False)
        if not _advapi32.GetSecurityDescriptorDacl(
            sd, ctypes.byref(dacl_present), ctypes.byref(p_dacl), ctypes.byref(dacl_defaulted)
        ) or not dacl_present.value:
            raise WinPlatformError("无法从 SDDL 提取 DACL")
        rc = _advapi32.SetNamedSecurityInfoW(
            ctypes.create_unicode_buffer(str(p)),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            p_dacl,
            None,
        )
        if rc != 0:
            raise WinPlatformError(f"SetNamedSecurityInfoW 失败（path={p}, rc={rc}）")
        return True
    finally:
        _kernel32.LocalFree(sd)


def inspect_path_acl(path: Path | str, expected_sid: str | None = None) -> dict[str, Any]:
    """只读审计指定路径的 Windows DACL，找出除当前用户/SYSTEM/Administrators 外的非预期授权 SID。"""
    p = Path(path)
    if not p.exists():
        return {"path": str(p), "exists": False, "secure": True, "unexpected_sids": []}
    if not IS_WINDOWS:
        return {"path": str(p), "exists": True, "secure": True, "unexpected_sids": [], "platform": "non_windows"}

    user_sid = (expected_sid or get_current_user_sid()).upper()
    allowed = _ALLOWED_SYSTEM_SIDS | {user_sid}
    p_dacl = wintypes.LPVOID()
    p_sd = wintypes.LPVOID()
    rc = _advapi32.GetNamedSecurityInfoW(
        str(p),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(p_dacl),
        None,
        ctypes.byref(p_sd),
    )
    if rc != 0:
        return {"path": str(p), "exists": True, "secure": False, "error": f"get_acl_rc_{rc}", "unexpected_sids": []}
    try:
        if not p_dacl.value:
            return {"path": str(p), "exists": True, "secure": False, "error": "null_dacl", "unexpected_sids": ["EVERYONE"]}
        asi = _ACL_SIZE_INFORMATION()
        if not _advapi32.GetAclInformation(
            p_dacl, ctypes.byref(asi), ctypes.sizeof(asi), _ACL_SIZE_INFORMATION_CLASS
        ):
            return {"path": str(p), "exists": True, "secure": False, "error": "acl_info_failed", "unexpected_sids": []}
        allowed_sids_found: list[str] = []
        unexpected: list[str] = []
        for idx in range(asi.AceCount):
            p_ace = wintypes.LPVOID()
            if not _advapi32.GetAce(p_dacl, idx, ctypes.byref(p_ace)):
                continue
            hdr = ctypes.cast(p_ace, ctypes.POINTER(_ACE_HEADER)).contents
            if hdr.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                continue
            sid_addr = p_ace.value + _ACCESS_ALLOWED_ACE.SidStart.offset
            try:
                s_str = _sid_ptr_to_string(ctypes.c_void_p(sid_addr)).upper()
            except WinPlatformError:
                continue
            if s_str not in allowed_sids_found:
                allowed_sids_found.append(s_str)
            if s_str not in allowed and s_str not in unexpected:
                unexpected.append(s_str)
        return {
            "path": str(p),
            "exists": True,
            "secure": len(unexpected) == 0,
            "allowed_sids": allowed_sids_found,
            "unexpected_sids": unexpected,
        }
    finally:
        _kernel32.LocalFree(p_sd)


def audit_root_acl(root: Path | str, expected_sid: str | None = None) -> dict[str, Any]:
    """只读审计数据根关键敏感路径的 ACL，不静默修改既有根；发现宽权限时给出修复命令。"""
    r = Path(root)
    if not r.exists():
        return {"state": "not_created", "secure": True, "issues": [], "remediation": []}
    user_sid = (expected_sid or get_current_user_sid()).upper()
    targets = [
        r / "secrets",
        r / "config",
        r / "logs",
        r / "control.token",
        r / "gateway.lock",
        r / "launcher.json",
    ]
    issues = []
    remediation = []
    checked = []
    for t in targets:
        if not t.exists():
            continue
        res = inspect_path_acl(t, user_sid)
        checked.append(res)
        if not res.get("secure", False):
            issues.append({
                "path": str(t),
                "unexpected_sids": res.get("unexpected_sids", []),
                "error": res.get("error"),
            })
            if t.is_dir():
                remediation.append(
                    f'icacls "{t}" /inheritance:r /grant:r "*{user_sid}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F"'
                )
            else:
                remediation.append(
                    f'icacls "{t}" /inheritance:r /grant:r "*{user_sid}:F" "*S-1-5-18:F"'
                )
    return {
        "state": "ok" if not issues else "insecure_acl",
        "secure": len(issues) == 0,
        "checked_count": len(checked),
        "issues": issues,
        "remediation": remediation,
    }


def write_control_token_file(root: Path | str, record: dict[str, Any]) -> Path:
    """原子写入 <root>/control.token 并收紧 ACL（仅当前用户 + SYSTEM 可读写）。"""
    dst = control_token_path(root)
    tmp = dst.parent / f".control.token.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    payload = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        if IS_WINDOWS:
            restrict_path_acl(tmp)
        os.replace(str(tmp), str(dst))
        if IS_WINDOWS:
            restrict_path_acl(dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dst


def remove_control_token_file(root: Path | str, expected_instance_id: str) -> None:
    p = control_token_path(root)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if data.get("instance_id") == expected_instance_id:
        p.unlink(missing_ok=True)


# ---------- Win32 受保护命名管道控制服务端与客户端 ----------

class WinControlPipeServer:
    """同用户受保护本机命名管道管理端（仅 Windows 启用）。"""

    def __init__(
        self,
        *,
        root: Path | str,
        control_token: str,
        instance_id: str,
        generation_id: str,
        handler: Callable[[str, dict[str, Any]], dict[str, Any]],
    ):
        if not IS_WINDOWS:
            raise WinPlatformError("WinControlPipeServer 仅支持 Windows")
        self.root = Path(root)
        self.sid = get_current_user_sid()
        self.pipe_path = pipe_name(self.sid, self.root)
        self.engine = ControlProtocolEngine(
            control_token=control_token,
            expected_sid=self.sid,
            instance_id=instance_id,
            generation_id=generation_id,
            handler=handler,
        )
        self._stop_event: int | None = None
        self._pipe_handle: int | None = None
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    def start(self) -> None:
        sddl = f"D:P(A;;GA;;;{self.sid})"
        sd = _sddl_to_sd(sddl)
        try:
            sa = _SECURITY_ATTRIBUTES()
            sa.nLength = ctypes.sizeof(_SECURITY_ATTRIBUTES)
            sa.lpSecurityDescriptor = sd
            sa.bInheritHandle = False
            h_pipe = _kernel32.CreateNamedPipeW(
                self.pipe_path,
                _PIPE_ACCESS_DUPLEX | _FILE_FLAG_OVERLAPPED | _FILE_FLAG_FIRST_PIPE_INSTANCE,
                _PIPE_TYPE_BYTE | _PIPE_READMODE_BYTE | _PIPE_WAIT | _PIPE_REJECT_REMOTE_CLIENTS,
                1,
                MAX_FRAME_BYTES,
                MAX_FRAME_BYTES,
                5000,
                ctypes.byref(sa),
            )
            if h_pipe == _INVALID_HANDLE_VALUE or not h_pipe:
                raise WinPlatformError(
                    f"CreateNamedPipeW 失败（pipe={self.pipe_path}, winerr={ctypes.get_last_error()}）"
                )
            self._pipe_handle = h_pipe
        finally:
            _kernel32.LocalFree(sd)

        ev = _kernel32.CreateEventW(None, True, False, None)
        if not ev:
            _kernel32.CloseHandle(self._pipe_handle)
            self._pipe_handle = None
            raise WinPlatformError(f"CreateEventW 失败（winerr={ctypes.get_last_error()}）")
        self._stop_event = ev
        self._thread = threading.Thread(target=self._serve_loop, name="win-control-pipe", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._stop_event:
            _kernel32.SetEvent(self._stop_event)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        if self._pipe_handle:
            _kernel32.CloseHandle(self._pipe_handle)
            self._pipe_handle = None
        if self._stop_event:
            _kernel32.CloseHandle(self._stop_event)
            self._stop_event = None

    def _get_client_sid(self, h_pipe: int) -> str | None:
        if not _advapi32.ImpersonateNamedPipeClient(h_pipe):
            return None
        try:
            h_tok = wintypes.HANDLE()
            if not _advapi32.OpenThreadToken(_kernel32.GetCurrentThread(), _TOKEN_QUERY, True, ctypes.byref(h_tok)):
                return None
            try:
                return _token_user_sid(h_tok.value)
            finally:
                _kernel32.CloseHandle(h_tok)
        except WinPlatformError:
            return None
        finally:
            _advapi32.RevertToSelf()

    def _serve_one_connection(self, h_pipe: int) -> None:
        greeting = self.engine.issue_challenge()
        greet_bytes = json.dumps({
            "protocol_version": greeting["protocol_version"],
            "challenge": greeting["challenge"],
            "instance_id": greeting["instance_id"],
            "generation_id": greeting["generation_id"],
        }, separators=(",", ":")).encode("utf-8")
        _overlapped_write_all(
            h_pipe,
            struct.pack(">I", len(greet_bytes)) + greet_bytes,
            timeout_ms=3000,
            stop_event=self._stop_event,
        )

        # 读取请求长度头（先验长度上限再分配缓冲区）
        hdr = _overlapped_read_exact(h_pipe, 4, timeout_ms=5000, stop_event=self._stop_event)
        (frame_len,) = struct.unpack(">I", hdr)
        try:
            self.engine.check_frame_length(frame_len)
        except PipeProtocolError as exc:
            err_body = json.dumps({"ok": False, "error": exc.code, "detail": exc.detail}).encode("utf-8")
            _overlapped_write_all(h_pipe, struct.pack(">I", len(err_body)) + err_body, timeout_ms=2000)
            _kernel32.FlushFileBuffers(h_pipe)
            return

        payload = _overlapped_read_exact(h_pipe, frame_len, timeout_ms=5000, stop_event=self._stop_event)
        # 在已读到客户端数据后调用 ImpersonateNamedPipeClient（Win32 契约要求至少完成一次读操作）
        caller_sid = self._get_client_sid(h_pipe)
        resp = self.engine.handle_request(
            caller_sid=caller_sid,
            issued_challenge=greeting["challenge"],
            issued_at=greeting["issued_at"],
            raw_payload=payload,
        )
        resp_bytes = json.dumps(resp, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        _overlapped_write_all(h_pipe, struct.pack(">I", len(resp_bytes)) + resp_bytes, timeout_ms=3000)
        _kernel32.FlushFileBuffers(h_pipe)

    def _serve_loop(self) -> None:
        h_pipe = self._pipe_handle
        if not h_pipe:
            return
        conn_ev = _kernel32.CreateEventW(None, True, False, None)
        if not conn_ev:
            return
        try:
            while not self._stopped.is_set():
                ov = _OVERLAPPED()
                ov.hEvent = conn_ev
                _kernel32.ResetEvent(conn_ev)
                connected = bool(_kernel32.ConnectNamedPipe(h_pipe, ctypes.byref(ov)))
                if not connected:
                    err = ctypes.get_last_error()
                    if err == _ERROR_PIPE_CONNECTED:
                        connected = True
                    elif err == _ERROR_IO_PENDING:
                        handles = (wintypes.HANDLE * 2)(conn_ev, self._stop_event)
                        w = _kernel32.WaitForMultipleObjects(2, handles, False, 500)
                        if w == _WAIT_OBJECT_0:
                            dummy = wintypes.DWORD(0)
                            connected = bool(_kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(dummy), False))
                        elif w == _WAIT_OBJECT_0 + 1:
                            _kernel32.CancelIo(h_pipe)
                            break
                        else:
                            _kernel32.CancelIo(h_pipe)
                            continue
                    else:
                        time.sleep(0.05)
                        continue
                if connected:
                    try:
                        self._serve_one_connection(h_pipe)
                    except PipeProtocolError:
                        pass
                    except Exception:  # noqa: BLE001 — 单次连接故障不影响主服务
                        pass
                    finally:
                        _kernel32.DisconnectNamedPipe(h_pipe)
        finally:
            _kernel32.CloseHandle(conn_ev)


def pipe_call(
    root: Path | str,
    action: str,
    *,
    control_token: str | None = None,
    target_instance: str = "",
    target_generation: str = "",
    request_id: str | None = None,
    extra: dict[str, Any] | None = None,
    timeout_ms: int = 5000,
    override_challenge: str | None = None,
    override_frame_len: int | None = None,
) -> dict[str, Any]:
    """向同用户同根的 Gateway 命名管道发起一次受认证控制请求。"""
    if not IS_WINDOWS:
        raise WinPlatformError("pipe_call 仅支持 Windows")
    tok_rec: dict[str, Any] = {}
    if control_token is None or not target_instance:
        try:
            tok_rec = json.loads(control_token_path(root).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PipeProtocolError("control_token_missing", str(exc)) from exc
    token = control_token if control_token is not None else str(tok_rec.get("control_token") or "")
    inst = target_instance or str(tok_rec.get("instance_id") or "")
    gen = target_generation or str(tok_rec.get("generation_id") or "")
    p_name = str(tok_rec.get("pipe_name") or pipe_name(get_current_user_sid(), root))
    req_id = request_id or secrets.token_hex(8)

    deadline = time.monotonic() + (timeout_ms / 1000.0)
    h_pipe = _INVALID_HANDLE_VALUE
    while True:
        h_pipe = _kernel32.CreateFileW(
            p_name,
            _GENERIC_READ | _GENERIC_WRITE,
            0,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OVERLAPPED | _SECURITY_SQOS_PRESENT | _SECURITY_IMPERSONATION,
            None,
        )
        if h_pipe != _INVALID_HANDLE_VALUE and h_pipe:
            break
        err = ctypes.get_last_error()
        if err == _ERROR_PIPE_BUSY and time.monotonic() < deadline:
            rem = max(50, int((deadline - time.monotonic()) * 1000))
            _kernel32.WaitNamedPipeW(p_name, min(rem, 500))
            continue
        if err == _ERROR_ACCESS_DENIED:
            raise PipeProtocolError("access_denied", f"无权访问控制管道：{p_name}")
        raise PipeProtocolError("pipe_unreachable", f"无法连接控制管道 {p_name}（winerr={err}）")

    try:
        rem_ms = max(500, int((deadline - time.monotonic()) * 1000))
        hdr = _overlapped_read_exact(h_pipe, 4, timeout_ms=rem_ms)
        (g_len,) = struct.unpack(">I", hdr)
        if g_len <= 0 or g_len > MAX_FRAME_BYTES:
            raise PipeProtocolError("bad_greeting_frame", f"长度异常：{g_len}")
        greet = json.loads(_overlapped_read_exact(h_pipe, g_len, timeout_ms=rem_ms).decode("utf-8"))
        challenge = override_challenge if override_challenge is not None else str(greet.get("challenge") or "")

        mac = compute_control_mac(
            token,
            challenge=challenge,
            request_id=req_id,
            action=action,
            target_instance=inst,
            target_generation=gen,
        )
        req_body: dict[str, Any] = {
            "protocol_version": PROTOCOL_VERSION,
            "challenge": challenge,
            "request_id": req_id,
            "action": action,
            "target_instance": inst,
            "target_generation": gen,
            "mac": mac,
        }
        if extra:
            req_body.update(extra)
        payload = json.dumps(req_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        frame_len = override_frame_len if override_frame_len is not None else len(payload)
        if override_frame_len is not None and override_frame_len > MAX_FRAME_BYTES:
            # 仅发送超长 4 字节头即可触发服务端分配前拦截，不浪费内存
            _overlapped_write_all(h_pipe, struct.pack(">I", frame_len), timeout_ms=rem_ms)
        else:
            _overlapped_write_all(h_pipe, struct.pack(">I", frame_len) + payload, timeout_ms=rem_ms)

        r_hdr = _overlapped_read_exact(h_pipe, 4, timeout_ms=rem_ms)
        (r_len,) = struct.unpack(">I", r_hdr)
        if r_len <= 0 or r_len > MAX_FRAME_BYTES:
            raise PipeProtocolError("bad_response_frame", f"响应帧长异常：{r_len}")
        r_body = _overlapped_read_exact(h_pipe, r_len, timeout_ms=rem_ms)
        return json.loads(r_body.decode("utf-8"))
    finally:
        _kernel32.CloseHandle(h_pipe)


# ---------- CLI 辅助入口（供 launcher 调用 Win32 句柄探测、受控清理、ACL 审计与管道请求） ----------

def _emit_json_utf8(obj: Any) -> None:
    data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _read_stdin_json_utf8() -> Any:
    raw = sys.stdin.buffer.read().decode("utf-8")
    return json.loads(raw)


def cmd_win_ctl(argv: list[str]) -> int:
    """内部只读/受控辅助命令：python -I -X utf8 -m atlasfabric_gateway _win_ctl <subcmd> ..."""
    if not argv:
        _emit_json_utf8({"ok": False, "error": "missing_subcommand"})
        return 2
    sub = argv[0]
    rest = argv[1:]
    try:
        if sub == "current-sid":
            _emit_json_utf8({"ok": True, "sid": get_current_user_sid()})
            return 0
        if sub == "inspect-pid":
            pid = int(rest[0])
            _emit_json_utf8(inspect_process(pid))
            return 0
        if sub == "audit-acl":
            root = rest[0]
            _emit_json_utf8(audit_root_acl(root))
            return 0
        if sub == "restrict-acl":
            target = rest[0]
            ok = restrict_path_acl(target)
            _emit_json_utf8({"ok": ok, "path": target})
            return 0
        if sub == "terminate-verified":
            payload = _read_stdin_json_utf8()
            res = terminate_verified_process(
                int(payload["pid"]),
                payload["expected"],
                wait_ms=int(payload.get("wait_ms", 5000)),
            )
            _emit_json_utf8(res)
            return 0 if res.get("ok") else 1
        if sub == "pipe-call":
            payload = _read_stdin_json_utf8()
            res = pipe_call(
                payload["root"],
                payload["action"],
                control_token=payload.get("control_token"),
                target_instance=str(payload.get("target_instance") or ""),
                target_generation=str(payload.get("target_generation") or ""),
                request_id=payload.get("request_id"),
                extra=payload.get("extra"),
                timeout_ms=int(payload.get("timeout_ms", 5000)),
                override_challenge=payload.get("override_challenge"),
                override_frame_len=payload.get("override_frame_len"),
            )
            _emit_json_utf8(res)
            return 0 if res.get("ok") else 1
    except PipeProtocolError as exc:
        _emit_json_utf8({"ok": False, "error": exc.code, "detail": exc.detail})
        return 1
    except Exception as exc:  # noqa: BLE001
        _emit_json_utf8({"ok": False, "error": "win_ctl_error", "detail": str(exc)})
        return 1
    _emit_json_utf8({"ok": False, "error": f"unknown_subcommand:{sub}"})
    return 2
