"""IF #141: verify actual upstream requests."""
import json
import unittest

from atlasfabric_gateway import cloud
from tests._harness import seed_upstreams
from tests.test_bridge_http import BodyStub, MSG, call
from tests.test_d4_source_addressing import _GwBase, _profile_cand
from tests.test_pools_config import _pool
from tests.test_pools_dataplane import _cloud


def addition(name):
    return {"type": "tool_addition", "tool": {"definition": {
        "name": name, "input_schema": {"type": "object"}}}}


class NativeRoutesTest(_GwBase):
    def test_dynamic_tool_on_direct_and_pooled_routes(self):
        stub = BodyStub({MSG: ("json", (200, {"ok": True}))})
        stub.start()
        self.addCleanup(stub.stop)
        seed_upstreams(self.gw.root, {"prof-a": {
            "base_url": stub.base_url, "anthropic_base_url": stub.base_url,
            "api_key": "pk", "models": ["prof-model"]}})
        cloud.write_cloud(self.gw.root, {"providers": {"prov-x": {
            "enabled": True, "anthropic_base": stub.base_url,
            "openai_base": None, "enabled_models": ["cloud-model"],
            "model_specs": {}, "aliases": {}}}, "retired_aliases": {}}, 0)
        pools = {
            "fabric-one": _pool(candidates=[_profile_cand("p1", 1, "prof-a", "prof-model")]),
            "fabric-two": _pool(candidates=[_cloud("c1", 1, "prov-x")]),
        }
        status, out = call(self.gw.base_url + "/admin/pools", "PUT",
                           {"expected_revision": 0, "pools": pools})
        self.assertEqual(status, 200, out)
        block = addition("lookup")
        text = {"type": "text", "text": "context"}
        user = {"role": "user", "content": "hello"}
        for model, target in [("prof-model", "prof-model"), ("fabric-one", "prof-model"),
                              ("prov-x/cloud-model", "cloud-model"), ("fabric-two", "cloud-model")]:
            with self.subTest(model=model):
                stub.received.clear()
                status, out = call(self.gw.base_url + MSG, "POST", {
                    "model": model, "max_tokens": 8, "messages": [
                        {"role": "system", "content": [text, block]}, user]})
                self.assertEqual(status, 200, out)
                self.assertEqual(json.loads(stub.received[0]["body"]), {
                    "model": target, "max_tokens": 8, "tools": [block["tool"]["definition"]],
                    "messages": [{"role": "system", "content": [text]}, user]})
