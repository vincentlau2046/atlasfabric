# 部署向导域测试（0.1.5 P4 Step 1）：options AF 适配（W2）+ search verbatim 归一化（W3）。
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from atlasfabric_gateway import deploy_wizard as dw
from atlasfabric_gateway import device as device_mod


def _engine(eid="my-vllm", etype="vllm"):
    return {eid: {"type": etype, "models": ["m"], "port": 9000,
                  "launch": {"argv": ["x"]}}}


class OptionsTest(unittest.TestCase):
    def test_shape_full(self):
        o = dw.deploy_options({}, os_name="darwin", arch="arm64",
                              host_profile={"source": "sysctl+vm_stat",
                                            "state": "unknown"})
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
        o = dw.deploy_options(engines, os_name="linux", arch="x86_64",
                              host_profile={"source": "nvidia-smi",
                                            "state": "ok",
                                            "gpus": [{"name": "synth",
                                                      "used_mb": 1,
                                                      "total_mb": 2,
                                                      "util_pct": 0}]})
        av = {e["id"]: e["available"] for e in o["engines"]}
        self.assertEqual(av, {"llama_cpp": False, "vllm": True, "sglang": False,
                              "docker": False})
        self.assertEqual(o["platform"]["nvidia"], True)

    def test_labels_present(self):
        o = dw.deploy_options({}, os_name="darwin", arch="arm64",
                              host_profile={"source": "sysctl+vm_stat",
                                            "state": "unknown"})
        for e in o["engines"]:
            self.assertTrue(e["label"])


class UnifiedProbeTest(unittest.TestCase):
    """K02 单源迁移（整体层票 8173522135③）：原 _probe_nvidia 五行为并入
    统一探测入口 device.host_facts——独立 nvidia-smi -L 已退场，行为语义
    一一保留（成功有卡=True；空列表/非零/缺二进制/超时=False）。"""

    def _facts(self, rc=0, out="", raise_exc=None):
        def runner(argv, capture_output=True, text=True, timeout=None):
            if raise_exc is not None:
                raise raise_exc
            return SimpleNamespace(returncode=rc, stdout=out, stderr="")
        return device_mod.host_facts(platform="linux", machine="x86_64",
                                     runner=runner)

    def test_gpu_lines_true(self):
        self.assertTrue(self._facts(0, "NVIDIA RTX 5090, 100, 8192, 0\n")
                        ["gpu_present"])

    def test_nonzero_exit_false(self):
        self.assertIs(self._facts(1, "GPU 0")["gpu_present"], False)

    def test_no_gpu_lines_false(self):
        self.assertIs(self._facts(0, "")["gpu_present"], False)

    def test_missing_binary_false(self):
        self.assertIs(self._facts(raise_exc=FileNotFoundError())
                      ["gpu_present"], False)

    def test_timeout_false(self):
        self.assertIs(self._facts(raise_exc=subprocess.TimeoutExpired(
            cmd="nvidia-smi", timeout=3))["gpu_present"], False)


class HostAwareOptionsTest(unittest.TestCase):
    """块11 O5 缺口2（S2）：deploy_options 宿主感知——host_profile 注入
    （device.py 画像），darwin 突出原生推荐并屏蔽 Linux CUDA 容器框架，
    linux 按 GPU 在场标注适配性；engines id 恒列与 available 语义不变。"""

    DARWIN_PROFILE = {"source": "sysctl+vm_stat", "state": "ok",
                      "chip": "synth-chip",
                      "mem_total_bytes": 16 * 1024 ** 3,
                      "mem_used_bytes": 8 * 1024 ** 3,
                      "inference_budget_bytes": 8 * 1024 ** 3}
    LINUX_GPU_PROFILE = {"source": "nvidia-smi", "state": "ok",
                         "gpus": [{"name": "synth-gpu", "used_mb": 1,
                                   "total_mb": 2, "util_pct": 0}],
                         "external_hint": False}
    LINUX_NOGPU_PROFILE = {"source": "nvidia-smi", "state": "unknown"}

    def _options(self, os_name, profile):
        return dw.deploy_options({}, os_name=os_name,
                                 arch="arm64" if os_name == "darwin" else "x86_64",
                                 host_profile=profile)

    def test_darwin_recommends_native_and_masks_linux_cuda(self):
        o = self._options("darwin", self.DARWIN_PROFILE)
        # id 恒列不变（既有 schema 枚举面）
        self.assertEqual([e["id"] for e in o["engines"]],
                         ["llama_cpp", "vllm", "sglang", "docker"])
        # P-O5-3（R-O5-8）：屏蔽面收窄为「仅 Linux CUDA 的容器框架」——
        # vllm/sglang（CUDA 形）屏蔽；docker 形态不限 CUDA，不误伤
        #（darwin 上用户自装非 CUDA docker 引擎仍可推荐/标注）。
        rec = {e["id"]: e["recommended"] for e in o["engines"]}
        self.assertEqual(rec, {"llama_cpp": True, "vllm": False,
                               "sglang": False, "docker": True})
        # darwin 原生 catalog 条目（进程形态）入推荐；docker 占位条目不在列
        self.assertIn("llm.mlx-synth", o["native_packs"])
        self.assertIn("llm.llama-cpp-metal-synth", o["native_packs"])
        self.assertNotIn("llm.darwin-stub", o["native_packs"])
        # platform_note 携带屏蔽说明 + 统一内存可用预算（画像集成）
        self.assertIn("CUDA", o["platform_note"])
        self.assertIn("原生", o["platform_note"])
        self.assertIn("8 GB", o["platform_note"])

    def test_linux_with_gpu_all_frameworks_adaptive(self):
        o = self._options("linux", self.LINUX_GPU_PROFILE)
        rec = {e["id"]: e["recommended"] for e in o["engines"]}
        self.assertEqual(rec, {"llama_cpp": True, "vllm": True,
                               "sglang": True, "docker": True})
        self.assertIn("检测到 NVIDIA GPU", o["platform_note"])

    def test_linux_without_gpu_masks_cuda_containers(self):
        o = self._options("linux", self.LINUX_NOGPU_PROFILE)
        rec = {e["id"]: e["recommended"] for e in o["engines"]}
        self.assertEqual(rec, {"llama_cpp": True, "vllm": False,
                               "sglang": False, "docker": False})
        self.assertIn("未检测到", o["platform_note"])

    def test_default_facts_from_device_module(self):
        # 缺省注入路径（K02 单源）：host_profile 未传 → 调 device.host_facts()
        # 一次取全（画像+GPU 结论同源）；不恢复双探测。
        facts = {"profile": self.LINUX_GPU_PROFILE, "gpu_present": True,
                 "gpu_signal": "present",
                 "gpu_reason": "检测到 NVIDIA GPU（合成）"}
        with patch.object(dw.device_mod, "host_facts",
                          return_value=facts) as hf:
            o = dw.deploy_options({}, os_name="linux", arch="x86_64")
        hf.assert_called_once_with()
        self.assertTrue(o["platform"]["nvidia"])
        self.assertIn("检测到 NVIDIA GPU", o["platform_note"])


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


class FactsLegacyPathAgreementTest(unittest.TestCase):
    """Mac 六票 8177504733 建议②：facts 注入口与 legacy 画像注入不漂移
    ——同源画像喂两路，platform/note 逐字一致（回归钉：legacy 面改动
    不得偏离事实层判定）。"""

    def test_linux_present_and_none_paths_agree(self):
        profile_ok = {"state": "ok", "gpus": [{"index": 0, "name": "n"}]}
        facts_present = {"gpu_signal": "present", "gpu_present": True,
                         "gpu_reason": "r", "profile": profile_ok}
        a = dw.deploy_options({}, os_name="linux", arch="x86_64",
                              facts=facts_present)
        b = dw.deploy_options({}, os_name="linux", arch="x86_64",
                              host_profile=profile_ok)
        self.assertTrue(a["platform"]["nvidia"])
        self.assertEqual(a["platform"], b["platform"])
        self.assertEqual(a["platform_note"], b["platform_note"])

        profile_none = {"state": "ok", "gpus": []}
        facts_none = {"gpu_signal": "none", "gpu_present": False,
                      "gpu_reason": "r", "profile": profile_none}
        c = dw.deploy_options({}, os_name="linux", arch="x86_64",
                              facts=facts_none)
        d = dw.deploy_options({}, os_name="linux", arch="x86_64",
                              host_profile=profile_none)
        self.assertFalse(c["platform"]["nvidia"])
        self.assertFalse(d["platform"]["nvidia"])
        self.assertEqual(c["platform"], d["platform"])
        self.assertEqual(c["platform_note"], d["platform_note"])

    def test_injected_facts_profile_fallback(self):
        # 补充票④（8187298149 nit）：注入 facts 而 host_profile 缺省——
        # 画像自 facts["profile"] 回退（darwin 面预算 note 真触画像内容）；
        # 生产路径 facts=None 不变
        profile_ok = {"state": "ok", "gpus": [{"index": 0, "name": "n"}],
                      "inference_budget_bytes": 8 * 1024 ** 3}
        facts = {"gpu_signal": "present", "gpu_present": True,
                 "gpu_reason": "r", "profile": profile_ok}
        a = dw.deploy_options({}, os_name="darwin", arch="arm64",
                              facts=facts)
        b = dw.deploy_options({}, os_name="darwin", arch="arm64",
                              host_profile=profile_ok)
        self.assertEqual(a["platform"], b["platform"])
        self.assertEqual(a["platform_note"], b["platform_note"])
        self.assertIn("8 GB", b["platform_note"])   # 前置：note 真含画像内容


if __name__ == "__main__":
    unittest.main()
