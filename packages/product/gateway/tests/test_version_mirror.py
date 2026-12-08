# S-1（Mac 评审）：网关制品自报版本须与产品包版本位一致。
# pyproject 自注释「version 镜像 atlasfabric_gateway/__init__.py，随版本位同
# bump」——漏 bump 时 Server 头、/api/status.version、config export、
# gateway.lock payload 全部自报旧版，版本追溯失真。
import json
import re
import unittest
from pathlib import Path

from atlasfabric_gateway import __version__


class VersionMirrorTest(unittest.TestCase):
    def test_gateway_version_mirrors_product_package(self):
        gateway_dir = Path(__file__).resolve().parent.parent  # .../gateway
        pyproject = (gateway_dir / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
        self.assertIsNotNone(m, "pyproject.toml 缺 version 字段")
        pkg = json.loads(
            (gateway_dir.parent / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(__version__, m.group(1),
                         "__init__ 与 pyproject 版本失镜")
        self.assertEqual(__version__, pkg["version"],
                         "网关自报版本与产品包版本位脱节")


if __name__ == "__main__":
    unittest.main()
