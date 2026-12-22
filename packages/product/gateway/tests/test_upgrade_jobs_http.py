"""T-08 · U3 断线续查——GET /admin/upgrade/jobs(/<id>) HTTP 契约。

回环守卫同族、no-store、任务目录白名单快照；未知/非法 ID 404。
"""

import json
import urllib.error
import urllib.request
import unittest

from tests._harness import GatewayFixture


def call(url: str):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


def _job(job_id, state="prepared", created=1000):
    return {
        "jobId": job_id, "idempotencyKey": f"k-{job_id}", "planId": f"p-{job_id}",
        "state": state, "rollbackCount": 0, "createdAt": created, "steps": [],
        "source": {"version": "0.1.51", "sha256": "a" * 64},
        "target": {"version": "0.1.52", "sha256": "b" * 64},
        "platform": "linux-x64", "prefix": "/usr/local", "root": "/x",
        "instance": {"pid": 1, "port": 9200},
    }


class UpgradeJobsHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _write_job(self, job_id, job):
        d = self.gw.root / "upgrade-jobs"
        d.mkdir(exist_ok=True)
        (d / f"job-{job_id}.json").write_text(json.dumps(job), encoding="utf-8")

    def test_list_jobs(self):
        self._write_job("a" * 16, _job("a" * 16, created=100))
        self._write_job("b" * 16, _job("b" * 16, created=200, state="succeeded"))
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs")
        self.assertEqual(code, 200)
        self.assertEqual([j["job_id"] for j in body["jobs"]], ["b" * 16, "a" * 16])
        self.assertNotIn("idempotencyKey", json.dumps(body))

    def test_get_job_by_id(self):
        self._write_job("c" * 16, _job("c" * 16))
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs/{'c' * 16}")
        self.assertEqual(code, 200)
        self.assertEqual(body["job_id"], "c" * 16)
        self.assertEqual(body["next_legal"], ["rehearsed", "failed_precheck"])

    def test_get_unknown_job_404(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs/{'d' * 16}")
        self.assertEqual(code, 404)
        self.assertEqual(body.get("error"), "job_not_found")

    def test_get_malformed_id_404_no_traversal(self):
        # 目录穿越形 ID 一律 404，绝不拼路径
        for bad in ("../evil", "abcd", "%2e%2e%2f", "e" * 16 + "/../../x"):
            code, _ = call(f"{self.gw.base_url}/admin/upgrade/jobs/{bad}")
            self.assertEqual(code, 404, bad)

    def test_empty_dir_lists_empty(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs")
        self.assertEqual(code, 200)
        self.assertEqual(body, {"jobs": []})


if __name__ == "__main__":
    unittest.main()
