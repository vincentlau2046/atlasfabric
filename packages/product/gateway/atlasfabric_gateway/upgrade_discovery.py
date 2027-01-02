"""Read-only update discovery for the official AtlasFabric product."""
import base64
import http.client
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

from .config import _atomic_write, read_integrity

PACKAGE = "@atlaswork/atlasfabric"
REGISTRY = "https://registry.npmjs.org/@atlaswork%2fatlasfabric/latest"
MAX_BYTES = 512 * 1024
TTL = 86400
RUNTIMES = {
    ("Darwin", "arm64"): "atlasfabric-runtime-darwin-arm64",
    ("Linux", "x86_64"): "atlasfabric-runtime-linux-x64",
    ("Windows", "AMD64"): "atlasfabric-runtime-win32-x64",
    ("Windows", "x86_64"): "atlasfabric-runtime-win32-x64",
}


def patch_version(value):
    if isinstance(value, str) and re.fullmatch(r"0\.1\.(0|[1-9][0-9]{0,8})", value):
        return int(value.split(".")[-1])
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_remote(url):
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(url, timeout=4) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("release data too large")
    return body


def _release_notes(changelog, version):
    sections = re.split(r"(?m)^## ", changelog)
    for section in sections[1:]:
        heading, _, body = section.partition("\n")
        if re.match(rf"^{re.escape(version)}(?=\s|（|$)", heading):
            return body.strip()[:4000] or None
    return None


def fetch_release():
    release = json.loads(_read_remote(REGISTRY))
    version, _ = _validate_release(release)
    try:
        url = ("https://raw.githubusercontent.com/vincentlau2046/atlasfabric/"
               f"v{version}/packages/product/CHANGELOG.md")
        release["notes"] = _release_notes(_read_remote(url).decode("utf-8"), version)
    except (OSError, ValueError, http.client.HTTPException):
        release["notes"] = None
    return release


def _validate_release(metadata):
    if not isinstance(metadata, dict) or metadata.get("name") != PACKAGE:
        raise ValueError("invalid package")
    version = metadata.get("version")
    dist = metadata.get("dist")
    integrity = dist.get("integrity") if isinstance(dist, dict) else None
    if patch_version(version) is None or not isinstance(integrity, str):
        raise ValueError("invalid release")
    algorithm, _, digest = integrity.partition("-")
    if algorithm != "sha512" or len(digest) != 88 or len(base64.b64decode(digest, validate=True)) != 64:
        raise ValueError("invalid release integrity")
    return version, integrity


class ReleaseCache:
    def __init__(self, fetch=fetch_release, clock=time.time, *, cache_path=None):
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._version = None
        self._integrity = None
        self._notes = None
        self._checked_at = None
        self._error = None
        self._retry_at = 0
        self._failures = 0
        self._checking = False
        self._cache_path = cache_path
        if cache_path is not None:
            self._load()

    def _load(self):
        try:
            with self._cache_path.open("rb") as stream:
                record = json.loads(stream.read(64 * 1024))
            version, integrity = _validate_release(record)
            checked_at = record.get("checked_at")
            if type(checked_at) in (int, float) and 0 < checked_at <= self._clock() and math.isfinite(checked_at):
                self._version, self._integrity, self._checked_at = version, integrity, checked_at
                self._notes = self._clean_notes(record)
        except (OSError, ValueError, RecursionError):
            pass

    @staticmethod
    def _clean_notes(record):
        notes = record.get("notes")
        return notes[:4000] if isinstance(notes, str) else None

    def _save(self, version, integrity, checked_at, notes):
        if self._cache_path is None:
            return
        try:
            _atomic_write(self._cache_path, {
                "name": PACKAGE, "version": version,
                "dist": {"integrity": integrity}, "checked_at": checked_at, "notes": notes,
            }, mode=0o600)
        except OSError:
            pass

    def snapshot(self):
        with self._lock:
            return self._snapshot()

    def _snapshot(self):
        return {
            "version": self._version, "integrity": self._integrity, "notes": self._notes,
            "checked_at": self._checked_at, "error": self._error, "checking": self._checking,
            "stale": (self._checked_at is None or self._error is not None
                      or self._clock() >= self._checked_at + TTL),
        }

    def refresh(self, *, manual=False, startup=False):
        with self._lock:
            now = self._clock()
            due = startup or self._snapshot()["stale"] or (
                manual and self._checked_at is not None and now >= self._checked_at + 30
            )
            if self._checking or now < self._retry_at or not due:
                return self._snapshot()
            self._checking = True
        try:
            record = self._fetch()
            version, integrity = _validate_release(record)
            notes = self._clean_notes(record)
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            with self._lock:
                self._error = "registry_unavailable_or_invalid"
                self._failures += 1
                self._retry_at = self._clock() + 30 * 2 ** min(self._failures - 1, 7)
        else:
            checked_at = self._clock()
            self._save(version, integrity, checked_at, notes)
            with self._lock:
                self._version, self._integrity = version, integrity
                self._notes = notes
                self._checked_at = checked_at
                self._error = None
                self._failures = 0
                self._retry_at = 0
        finally:
            with self._lock:
                self._checking = False
        return self.snapshot()


def version_report(installed, running, runtime, release):
    latest = release.get("version")
    current, target = patch_version(installed), patch_version(latest)
    return {
        "installed": installed, "running": running, "runtime": runtime, "latest": latest,
        "update_available": current is not None and target is not None and target > current,
        "restart_required": bool(installed and running and installed != running),
        "checked_at": release.get("checked_at"), "stale": release.get("stale", True),
        "checking": release.get("checking", False),
        "release_notes": release.get("notes"),
        "target_integrity": release.get("integrity"), "error": release.get("error"),
        # U3（0.1.52）：执行器已具备（plan/jobs 提交面在册）；eligible 仍由
        # local_report 的真实阻断清单决定（兼容证据/监督核验随放行演练补齐）。
        "eligible": False, "blockers": [],
    }


def _stored_bytes(root, paths):
    size = 0
    for relative in paths:
        try:
            size += (root / relative).stat().st_size
        except FileNotFoundError:
            continue
    return size


def local_report(root, running, release, *, instance_token=None):
    """Read local evidence; return only versions and reason codes."""
    from .requestlog import RequestLog
    from .upgrade import MANAGED_STORES, _db_user_version

    installed = None
    blockers = ["compatibility_unverified", "rollback_artifact_unverified"]
    filename = os.environ.get("ATLASFABRIC_PACKAGE_MANIFEST")
    if filename:
        try:
            manifest = json.loads(Path(filename).read_text(encoding="utf-8"))
            if isinstance(manifest, dict) and manifest.get("name") == PACKAGE:
                candidate = manifest.get("version")
                if patch_version(candidate) is not None:
                    installed = candidate
        except (OSError, ValueError):
            pass

    platform_runtime = RUNTIMES.get((platform.system(), platform.machine()))
    runtime = None
    if platform_runtime:
        try:
            runtime = (root / "runtime" / platform_runtime / ".extracted").read_text(
                encoding="utf-8").strip()
        except (OSError, ValueError):
            pass
    report = version_report(installed, running,
                            runtime if patch_version(runtime) is not None else None, release)
    if installed:
        package_dir = Path(filename).resolve().parent
        if not os.access(package_dir.parent, os.W_OK):
            blockers.append("install_prefix_not_writable")
        try:
            free = min(shutil.disk_usage(package_dir).free, shutil.disk_usage(root).free)
            managed_bytes = _stored_bytes(root, (*MANAGED_STORES, "data/requests.db-wal"))
            # Lower bound for the installed binaries plus two copies of persisted data.
            # The executor must measure the verified target and full snapshot separately.
            minimum = 128 * 1024 * 1024 + 2 * managed_bytes
            if free < minimum:
                blockers.append("disk_space_insufficient")
        except OSError:
            blockers.append("disk_space_unknown")
    else:
        blockers.append("install_ownership_unknown")
    if not platform_runtime:
        blockers.append("unsupported_platform")
    if not shutil.which("node") or not (shutil.which("npm") or shutil.which("npm.cmd")):
        blockers.append("node_or_npm_unavailable")
    try:
        launcher = json.loads((root / "launcher.json").read_text(encoding="utf-8"))
        if (not isinstance(launcher, dict) or not instance_token
                or launcher.get("token") != instance_token or launcher.get("pid") != os.getpid()):
            blockers.append("instance_ownership_unknown")
    except (OSError, ValueError, RecursionError):
        blockers.append("instance_ownership_unknown")
    blockers.append("service_manager_unverified")
    if any(state in ("corrupted", "external_unversioned") for state in read_integrity(root).values()):
        blockers.append("configuration_integrity_failed")
    try:
        schema = _db_user_version(root / "data" / "requests.db")
    except sqlite3.Error:
        schema = None
    if schema is None:
        blockers.append("database_schema_unknown")
    elif schema != RequestLog.SCHEMA_VERSION:
        blockers.append("database_schema_mismatch")
    report["database_schema"] = schema
    report["blockers"].extend(blockers)
    if not report["target_integrity"] or report["stale"]:
        report["blockers"].append("release_evidence_unavailable")
    if report["latest"] is not None and installed and not report["update_available"]:
        report["blockers"].append("no_newer_release")
    return report
