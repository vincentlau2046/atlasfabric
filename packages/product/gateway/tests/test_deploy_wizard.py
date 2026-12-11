# 部署向导域测试（0.1.5 P4 Step 1）：options AF 适配（W2）+ search verbatim 归一化（W3）。
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from atlasfabric_gateway import deploy_wizard as dw


def _engine(eid="my-vllm", etype="vllm"):
    return {eid: {"type": etype, "models": ["m"], "port": 9000,
                  "launch": {"argv": ["x"]}}}


class OptionsTest(unittest.TestCase):
    def test_shape_full(self):
        o = dw.deploy_options({}, has_nvidia=False, os_name="darwin", arch="arm64")
        self.assertEqual(o["capabilities"], ["llm", "embedding", "tts", "asr", "ocr"])
        # R-O3-6：容器形态引擎 id 入列（块9 O3 S5）
        self.assertEqual([e["id"] for e in o["engines"]],
                         ["llama_cpp", "vllm", "sglang", "docker"])
        self.assertEqual(o["platform"], {"os": "darwin", "arch": "arm64", "nvidia": False})
        # W2：全引擎仅 packs-catalog（GGUF/local-dir 本版本全裁——UI 不得开启走不通通道）
        self.assertEqual(o["deployment_modes"],
                         {"llama_cpp": ["packs-catalog"], "vllm": ["packs-catalog"],
                          "sglang": ["packs-catalog"], "docker": ["packs-catalog"]})

    def test_available_from_declared_types(self):
        engines = {"my-vllm": {"type": "vllm"}, "stub": {"type": "generic"}}
        o = dw.deploy_options(engines, has_nvidia=True, os_name="linux", arch="x86_64")
        av = {e["id"]: e["available"] for e in o["engines"]}
        self.assertEqual(av, {"llama_cpp": False, "vllm": True, "sglang": False,
                              "docker": False})
        self.assertEqual(o["platform"]["nvidia"], True)

    def test_labels_present(self):
        o = dw.deploy_options({}, has_nvidia=False, os_name="darwin", arch="arm64")
        for e in o["engines"]:
            self.assertTrue(e["label"])


class NvidiaProbeTest(unittest.TestCase):
    def _probe(self, rc=0, out=""):
        fake = SimpleNamespace(returncode=rc, stdout=out, stderr="")
        with patch.object(dw.subprocess, "run", return_value=fake):
            return dw._probe_nvidia()

    def test_gpu_lines_true(self):
        self.assertTrue(self._probe(0, "GPU 0: NVIDIA RTX 5090\n"))

    def test_nonzero_exit_false(self):
        self.assertIs(self._probe(1, "GPU 0"), False)

    def test_no_gpu_lines_false(self):
        self.assertIs(self._probe(0, ""), False)

    def test_missing_binary_false(self):
        with patch.object(dw.subprocess, "run", side_effect=FileNotFoundError()):
            self.assertIs(dw._probe_nvidia(), False)

    def test_timeout_false(self):
        with patch.object(dw.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired(cmd="nvidia-smi", timeout=3)):
            self.assertIs(dw._probe_nvidia(), False)


def _row(path="org", name="m1", downloads=5, pipelines=None):
    return {"Path": path, "Name": name, "Downloads": downloads,
            "Pipelines": pipelines if pipelines is not None else []}


def _page(models, total=42):
    return {"Data": {"Model": {"Models": models, "TotalCount": total}}}


class SearchTest(unittest.TestCase):
    def test_normalizes_rows(self):
        r = dw.search_models(transport=lambda u, p: _page([_row()]), q="qwen")
        self.assertEqual(r["total"], 42)
        self.assertEqual(r["models"][0]["id"], "org/m1")
        self.assertEqual(r["models"][0]["name"], "m1")
        self.assertEqual(r["models"][0]["downloads"], 5)
        self.assertEqual(r["models"][0]["capability_guess"], "llm")
        self.assertIsNone(r["models"][0]["pipeline"])

    def test_payload_shape(self):
        seen = {}

        def t(url, payload):
            seen["url"], seen["payload"] = url, payload
            return _page([], 0)

        dw.search_models(transport=t, q="q", page=3)
        self.assertEqual(seen["url"], dw.MODELSCOPE_SEARCH_URL)
        self.assertEqual(seen["payload"], {"Name": "q", "PageSize": 20, "PageNumber": 3})

    def test_invalid_request_gates(self):
        for q in ("", "   ", "a..b", "x" * 201):
            r = dw.search_models(transport=lambda u, p: _page([], 0), q=q)
            self.assertEqual(r["code"], "invalid_request", q)

    def test_page_bounds(self):
        for page in (0, -1, 101):
            r = dw.search_models(transport=lambda u, p: _page([], 0), q="q", page=page)
            self.assertEqual(r["code"], "invalid_request")

    def test_transport_failure_normalized(self):
        def boom(u, p):
            raise OSError("net down")

        r = dw.search_models(transport=boom, q="q")
        self.assertEqual(r["code"], "search_failed")
        self.assertIn("search_failed", r["error"])

    def test_malformed_responses_normalized(self):
        for raw in (None, [], {}, {"Data": None}, {"Data": {}},
                    {"Data": {"Model": None}}, {"Data": {"Model": {"Models": None}}}):
            r = dw.search_models(transport=lambda u, p, raw=raw: raw, q="q")
            self.assertEqual(r["code"], "search_failed", raw)

    def test_row_garbage_skipped(self):
        models = [_row(), "junk", {"Path": None}, _row(path="a/b"), _row(name="../x")]
        r = dw.search_models(transport=lambda u, p: _page(models, 5), q="q")
        self.assertEqual(len(r["models"]), 1)
        self.assertEqual(r["total"], 5)

    def test_capability_guess_embedding(self):
        models = [_row(name="text-embedding-v3", pipelines=["Feature-Extraction"])]
        r = dw.search_models(transport=lambda u, p: _page(models, 1), q="embed")
        self.assertEqual(r["models"][0]["capability_guess"], "embedding")

    def test_row_id_component_and_pipeline_type_guards(self):
        # 终审 Minor：id 恒两段（Path/Name 各自不得含 /）；pipeline 仅收字符串项
        models = [
            _row(name="a/b"),                       # Name 含 / → 三段 id，跳过
            _row(pipelines=[{"k": 1}]),             # 非字符串项滤除 → pipeline None，能力按名猜
            _row(pipelines=["Chat"]),               # 正常
        ]
        r = dw.search_models(transport=lambda u, p: _page(models, 3), q="q")
        self.assertEqual(len(r["models"]), 2)       # 仅 Name 含 / 的行跳过
        m0 = r["models"][0]
        self.assertEqual(m0["id"], "org/m1")
        self.assertIsNone(m0["pipeline"])                # 对象项不外泄
        self.assertEqual(m0["capability_guess"], "llm")  # blob 不受对象项影响
        self.assertEqual(r["models"][1]["pipeline"], "Chat")


if __name__ == "__main__":
    unittest.main()
