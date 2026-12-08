# 块3 T4 RED：短名与别名转发同一规范 ID（§1.1 单目标解析与恢复）。
# 旧行为：别名指向 spec 短名时别名环原样返回短名（floor 命中即返），直连
# 短名却经 model_specs 解析为 model_id——同一逻辑模型两个转发名，供应商可能
# 404 短名。修法：别名目标若命中 model_specs 同样规范化为 model_id；记账
# 保留客户端请求名（_record 用原 model，server 侧既有语义）。
import unittest

from atlasfabric_gateway.cloud import resolve_cloud_model

_PROVIDER = {
    "enabled": True,
    "model_specs": {
        "spec-short": {"model_id": "vendor/canonical-model-1", "enabled": True},
    },
    "aliases": {"my-alias": "spec-short"},
    "enabled_models": ["spec-short"],
}


class AliasCanonicalTest(unittest.TestCase):
    def test_alias_resolves_to_canonical_model_id(self):
        hit = resolve_cloud_model({"p": _PROVIDER}, "my-alias")
        self.assertEqual(hit, ("p", "vendor/canonical-model-1"))

    def test_direct_short_name_resolves_to_same_canonical_id(self):
        hit = resolve_cloud_model({"p": _PROVIDER}, "spec-short")
        self.assertEqual(hit, ("p", "vendor/canonical-model-1"))

    def test_alias_to_plain_enabled_model_unchanged(self):
        """别名指向 enabled_models 普通名（非 spec 短名）：原样返回（无规范形
        可归一，等价直连）。"""
        provider = {**_PROVIDER, "aliases": {"plain-alias": "plain-model"},
                    "enabled_models": ["plain-model", "spec-short"]}
        hit = resolve_cloud_model({"p": provider}, "plain-alias")
        self.assertEqual(hit, ("p", "plain-model"))


if __name__ == "__main__":
    unittest.main()
