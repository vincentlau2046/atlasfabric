"""Tests for the read-only upgrade discovery shared by CLI and gateway."""
from atlasfabric_gateway.upgrade_discovery import ReleaseCache, version_report

INTEGRITY = "sha512-" + "A" * 86 + "=="


def test_distinct_version_sources_and_numeric_patch_comparison():
    report = version_report("0.1.9", "0.1.8", None, {"version": "0.1.10"})
    assert report["installed"] == "0.1.9"
    assert report["running"] == "0.1.8"
    assert report["runtime"] is None
    assert report["latest"] == "0.1.10"
    assert report["update_available"] is True
    assert report["restart_required"] is True


def test_cache_retains_good_release_after_failure():
    now = 1000

    def fetch_release():
        if now > 1000:
            raise TimeoutError
        return {"name": "@atlaswork/atlasfabric", "version": "0.1.50",
                "dist": {"integrity": INTEGRITY}}

    cache = ReleaseCache(fetch_release, clock=lambda: now)
    assert cache.refresh()["version"] == "0.1.50"
    now += 86401
    stale = cache.refresh()
    assert stale["version"] == "0.1.50"
    assert stale["stale"] is True
    assert stale["checked_at"] == 1000


def test_prerelease_is_not_an_upgrade_target():
    cache = ReleaseCache(lambda: {
        "name": "@atlaswork/atlasfabric", "version": "0.1.50-beta.1",
        "dist": {"integrity": INTEGRITY},
    })
    assert cache.refresh()["version"] is None


def test_reads_and_concurrent_requests_do_not_wait_on_registry():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started = Event()
    release = Event()
    attempts = []

    def fetch():
        attempts.append(True)
        started.set()
        assert release.wait(2)
        return {"name": "@atlaswork/atlasfabric", "version": "0.1.50",
                "dist": {"integrity": INTEGRITY}}

    cache = ReleaseCache(fetch)
    with ThreadPoolExecutor() as pool:
        first = pool.submit(cache.refresh)
        try:
            assert started.wait(2)
            assert cache.snapshot()["checking"]
            assert cache.refresh(manual=True)["checking"]
        finally:
            release.set()
        assert first.result(timeout=2)["version"] == "0.1.50"
    assert len(attempts) == 1


def test_http_status_and_refresh_share_release_state(tmp_path, monkeypatch):
    import json
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    import pytest
    from atlasfabric_gateway import __version__, upgrade_discovery
    from tests._harness import GatewayFixture

    manifest = tmp_path / "package.json"
    manifest.write_text('{"name":"@atlaswork/atlasfabric","version":"0.1.51"}')
    monkeypatch.setenv("ATLASFABRIC_PACKAGE_MANIFEST", str(manifest))
    attempts = []
    def fetch():
        attempts.append(True)
        return {"name": "@atlaswork/atlasfabric", "version": "0.1.52",
                "dist": {"integrity": INTEGRITY}}

    cache = ReleaseCache(fetch)
    monkeypatch.setattr(upgrade_discovery, "ReleaseCache", lambda: cache)
    gw = GatewayFixture()

    def request(path, method="GET", headers=None):
        req = Request(gw.base_url + "/admin/upgrade/" + path,
                      method=method, headers=headers or {})
        with urlopen(req, timeout=3) as response:
            assert response.headers["Cache-Control"] == "no-store"
            return json.load(response)

    try:
        before = request("status")
        assert not attempts
        assert before["installed"] == "0.1.51"
        assert before["running"] == __version__
        assert before["runtime"] is None
        with pytest.raises(HTTPError) as exc:
            request("check", "POST", {"Origin": "https://example.invalid"})
        assert exc.value.code == 403
        assert not attempts
        refreshed = request("check", "POST")
        assert refreshed["latest"] == "0.1.52"
        assert refreshed["update_available"]
        assert not refreshed["eligible"]
        assert request("status") == refreshed
        assert len(attempts) == 1

        # A broken configuration blocks cutover even with the current DB schema.
        from atlasfabric_gateway.config import profiles_path

        profiles = profiles_path(gw.root)
        profiles.write_text("{")
        rejected = request("status")
        assert rejected["database_schema"] == refreshed["database_schema"]
        assert "configuration_integrity_failed" in rejected["blockers"]
        assert not rejected["eligible"]
        assert profiles.read_text() == "{"
        with urlopen(gw.base_url + "/healthz", timeout=3) as response:
            assert json.load(response) == {"ok": True}
    finally:
        gw.stop()
        gw.cleanup()


def test_restart_offline_retains_last_success(tmp_path):
    cache_path = tmp_path / "release.json"
    metadata = {"name": "@atlaswork/atlasfabric", "version": "0.1.51",
                "dist": {"integrity": INTEGRITY}}
    first = ReleaseCache(lambda: metadata, clock=lambda: 1000, cache_path=cache_path)
    assert first.refresh()["checked_at"] == 1000

    def offline():
        raise TimeoutError

    second = ReleaseCache(offline, clock=lambda: 1100, cache_path=cache_path)
    assert second.refresh(startup=True)["stale"] is True
    assert second.snapshot()["version"] == "0.1.51"
    assert second.snapshot()["checked_at"] == 1000
    assert cache_path.stat().st_mode & 0o777 == 0o600


def test_preflight_reports_incompatible_schema_without_changing_database(tmp_path):
    import sqlite3

    from atlasfabric_gateway.upgrade_discovery import local_report

    data = tmp_path / "data"
    data.mkdir()
    db = data / "requests.db"
    connection = sqlite3.connect(db)
    try:
        connection.execute("PRAGMA user_version=123")
    finally:
        connection.close()
    before = db.read_bytes()

    report = local_report(tmp_path, "0.1.50", {})
    assert report["database_schema"] == 123
    assert "database_schema_mismatch" in report["blockers"]
    assert "instance_ownership_unknown" in report["blockers"]
    assert not report["eligible"]
    assert db.read_bytes() == before


def test_corrupt_deep_cache_is_ignored(tmp_path):
    cache_path = tmp_path / "release.json"
    cache_path.write_text("[" * 1800)
    assert ReleaseCache(cache_path=cache_path).snapshot()["stale"]


def test_foreign_runtime_does_not_supply_active_marker(tmp_path, monkeypatch):
    from atlasfabric_gateway.upgrade_discovery import local_report

    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr("platform.machine", lambda: "arm64")
    foreign = tmp_path / "runtime" / "atlasfabric-runtime-linux-x64"
    foreign.mkdir(parents=True)
    (foreign / ".extracted").write_text("0.1.50")
    assert local_report(tmp_path, "0.1.50", {})["runtime"] is None


def test_release_notes_match_only_the_requested_version():
    from atlasfabric_gateway.upgrade_discovery import _release_notes

    changelog = "# Log\n\n## 0.1.500（date）\nOther\n\n## 0.1.50（date）\nTarget\n\n### Details\nText\n\n## 0.1.49\nOld"
    assert _release_notes(changelog, "0.1.50") == "Target\n\n### Details\nText"
    assert _release_notes(changelog, "0.1.5") is None


def test_disk_minimum_includes_copy_space_for_managed_stores(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from atlasfabric_gateway.upgrade_discovery import local_report

    manifest = tmp_path / "package.json"
    manifest.write_text('{"name":"@atlaswork/atlasfabric","version":"0.1.50"}')
    monkeypatch.setenv("ATLASFABRIC_PACKAGE_MANIFEST", str(manifest))
    monkeypatch.setattr("shutil.disk_usage", lambda path: SimpleNamespace(free=128 * 1024 * 1024 + 1))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "profiles.json").write_text("{}")
    report = local_report(tmp_path, "0.1.50", {})
    assert "disk_space_insufficient" in report["blockers"]
    assert "service_manager_unverified" in report["blockers"]
    assert not report["eligible"]
