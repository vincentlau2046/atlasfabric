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
