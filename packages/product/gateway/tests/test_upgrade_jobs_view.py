"""T-08 · U3 断线续查——网关侧任务目录读面（upgrade_jobs_view）。

与 bin/upgrade-registry.cjs 同源（<root>/upgrade-jobs 的 job-*.json），
按字段白名单投影（FR-17 脱敏：幂等键、计划引用、本机路径、实例归属
不入 HTTP 面）；损坏文件跳过，空/缺目录=零任务。
"""

import json
import os

from atlasfabric_gateway import upgrade_jobs_view as ujv


def _write_job(root, job_id, body, *, corrupt=False):
    d = os.path.join(root, "upgrade-jobs")
    os.makedirs(d, exist_ok=True)
    name = f"job-{job_id}.json"
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        if corrupt:
            f.write("{broken")
        else:
            json.dump(body, f)


def _job(job_id, state="prepared", created=1000, steps=None, rollback=0):
    return {
        "jobId": job_id, "idempotencyKey": f"k-{job_id}", "planId": f"p-{job_id}",
        "planDigest": "d" * 64, "state": state, "rollbackCount": rollback,
        "createdAt": created,
        "steps": steps or [],
        "source": {"version": "0.1.51", "sha256": "a" * 64},
        "target": {"version": "0.1.52", "sha256": "b" * 64},
        "platform": "linux-x64", "prefix": "/usr/local", "root": "/home/x/.atlasfabric",
        "instance": {"pid": 1, "port": 9200},
    }


def test_snapshot_whitelist(tmp_path):
    """快照只含白名单字段——凭据形/路径/实例归属不出现。"""
    _write_job(tmp_path, "abc", _job("abc"))
    snap = ujv.job_snapshot(os.path.join(tmp_path, "upgrade-jobs", "job-abc.json"))
    assert snap is not None
    assert set(snap) == {"job_id", "state", "terminal", "next_legal", "rollback_count",
                         "created_at", "updated_at", "steps_total", "steps",
                         "source", "target", "platform"}
    assert snap["job_id"] == "abc"
    assert snap["state"] == "prepared"
    assert snap["terminal"] is False
    assert snap["next_legal"] == ["rehearsed", "failed_precheck"]
    assert snap["target"] == {"version": "0.1.52", "sha256": "b" * 64}
    assert snap["source"] == {"version": "0.1.51"}
    assert "idempotency_key" not in snap and "prefix" not in snap and "instance" not in snap


def test_snapshot_terminal_and_steps_tail(tmp_path):
    steps = [{"seq": i, "step": f"s{i}", "detail": "", "at": 1000 + i} for i in range(1, 8)]
    _write_job(tmp_path, "abc", _job("abc", state="succeeded", steps=steps))
    snap = ujv.job_snapshot(os.path.join(tmp_path, "upgrade-jobs", "job-abc.json"))
    assert snap["terminal"] is True and snap["next_legal"] == []
    assert snap["steps_total"] == 7
    assert [s["step"] for s in snap["steps"]] == ["s3", "s4", "s5", "s6", "s7"]
    assert snap["updated_at"] == 1007


def test_snapshot_recovery_required_is_terminal(tmp_path):
    _write_job(tmp_path, "rr", _job("rr", state="recovery_required"))
    snap = ujv.job_snapshot(os.path.join(tmp_path, "upgrade-jobs", "job-rr.json"))
    assert snap["terminal"] is True


def test_snapshot_missing_or_corrupt_returns_none(tmp_path):
    assert ujv.job_snapshot(os.path.join(tmp_path, "upgrade-jobs", "job-nope.json")) is None
    _write_job(tmp_path, "bad", {}, corrupt=True)
    assert ujv.job_snapshot(os.path.join(tmp_path, "upgrade-jobs", "job-bad.json")) is None


def test_list_jobs_newest_first_skip_corrupt(tmp_path):
    _write_job(tmp_path, "old", _job("old", created=100))
    _write_job(tmp_path, "new", _job("new", created=200))
    _write_job(tmp_path, "bad", {}, corrupt=True)
    (os.path.join(tmp_path, "upgrade-jobs", "intent-x-0001.json"))
    with open(os.path.join(tmp_path, "upgrade-jobs", "intent-x-0001.json"), "w") as f:
        f.write("{}")
    snaps = ujv.list_job_snapshots(os.path.join(tmp_path, "upgrade-jobs"))
    assert [s["job_id"] for s in snaps] == ["new", "old"]


def test_list_jobs_missing_dir_empty(tmp_path):
    assert ujv.list_job_snapshots(os.path.join(tmp_path, "upgrade-jobs")) == []
