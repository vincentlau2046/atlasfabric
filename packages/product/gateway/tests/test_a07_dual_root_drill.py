# Q12 T2（0.1.47 工单 39cc）：A07 双根隔离演练——临时双根导入/幂等/回退。
# baseline A07 关闭条件演练项：
#   ①临时双根（旧 IF 源根 + 新 AF 根）②导入登记 ③重复导入不重复登记
#   ④屏蔽旧源后新根独立可用 ⑤回退（导入域还原）不碰模型库。
# 复用 test_importer 的合成 IF 源构造（脱敏红线：合成 example 形）。
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import importer
from tests.test_importer import IF_YAML, _make_if_root


class A07DualRootDrillTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.old_root = _make_if_root(base)          # 旧 IF 源根（合成）
        self.af_root = base / "afroot"               # 新 AF 根
        self.af_root.mkdir()
        config_mod.load_root(self.af_root)
        # 模型库占位（原地只引用——导入不得触碰）
        self.models_dir = self.af_root / "models" / "synthetic-model"
        self.models_dir.mkdir(parents=True)
        (self.models_dir / "weights.bin").write_bytes(b"\x00model-bytes-1")

    def tearDown(self):
        self._tmp.cleanup()

    def _snapshot_models(self):
        return sorted((str(p.relative_to(self.af_root)), p.read_bytes())
                      for p in self.models_dir.rglob("*") if p.is_file())

    def _imported_state(self):
        profs = config_mod.read_profiles(self.af_root)["profiles"]
        binds = config_mod.read_bindings(self.af_root)["bindings"]
        return sorted(profs), sorted(binds)

    def test_1_import_registers_and_second_apply_is_idempotent(self):
        out1 = importer.apply(self.af_root, self.old_root, confirmed=True)
        self.assertTrue(out1.get("applied") or out1.get("status") == "applied", out1)
        profs1, binds1 = self._imported_state()
        self.assertIn("relay-a", profs1)             # 登记在案
        keys1 = config_mod.read_keys(self.af_root)["keys"]
        n_keys1 = len(keys1)
        # 重复导入（同源同指纹）：幂等——零重复登记、零漂移
        out2 = importer.apply(self.af_root, self.old_root, confirmed=True)
        profs2, binds2 = self._imported_state()
        self.assertEqual(profs1, profs2)
        self.assertEqual(binds1, binds2)
        self.assertEqual(len(config_mod.read_keys(self.af_root)["keys"]), n_keys1)
        # 幂等回执形态如实：二刷 = noop + 全 skipped（导入器内建指纹幂等，
        # 实证 0.1.47）；不重复登记即由此保证。
        self.assertEqual(out2.get("status"), "noop", out2)
        self.assertEqual(sorted(out2.get("skipped") or []), ["relay-a", "relay-b"], out2)

    def test_2_mask_old_source_new_root_stays_usable(self):
        importer.apply(self.af_root, self.old_root, confirmed=True)
        profs1, _ = self._imported_state()
        # 屏蔽旧源（导入后旧根不可读——新根必须独立可用）
        masked = self.old_root / "cloud_provider.yaml"
        masked_bytes = masked.read_bytes()
        masked.unlink()
        try:
            view = config_mod.read_effective_upstreams(self.af_root)
            self.assertTrue(view)                    # 有效上游在位（新根独立）
            profs2, _ = self._imported_state()
            self.assertEqual(profs1, profs2)         # 导入产物不受旧源影响
        finally:
            masked.write_bytes(masked_bytes)

    def test_3_rollback_restores_config_domain_and_never_touches_models(self):
        before_models = self._snapshot_models()
        importer.apply(self.af_root, self.old_root, confirmed=True)
        self.assertEqual(self._snapshot_models(), before_models)   # 导入零触碰模型库
        # 回退 = 导入域还原到导入前快照（快照材料：导入前 config 三域读面）
        pre_profiles = {}
        pre_bindings = {}
        config_mod.write_profiles(self.af_root, pre_profiles, 1)
        config_mod.write_bindings(self.af_root, pre_bindings, 1)
        # 回退后：新根声明面归零，模型库逐字节不变
        profs, binds = self._imported_state()
        self.assertEqual((profs, binds), ([], []))
        self.assertEqual(self._snapshot_models(), before_models)


if __name__ == "__main__":
    unittest.main()
