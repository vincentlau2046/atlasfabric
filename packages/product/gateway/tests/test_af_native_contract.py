# Q09 T3（0.1.44 工单 39cc，A02 收口）：AF 原生域契约源防漏登钉。
# 从 server.py do_GET/do_POST 分派提取路由字面，与
# docs/architecture/af-native-api-contract.md 登载集双向比对：
#   - 源码新增 AF 原生族端点未登载 → 红（防漏登）；
#   - 文档幽灵行（源码已无此端点）→ 红（防陈旧）。
# 表格行格式即解析契约：`| `路径` | 方法 | 门 | 语义 | 实现锚点 |`。
import re
import unittest
from pathlib import Path

_GATEWAY = Path(__file__).resolve().parent.parent
_SERVER_SRC = (_GATEWAY / "atlasfabric_gateway" / "server.py").read_text(
    encoding="utf-8")
_REPO_ROOT = _GATEWAY.parent.parent.parent
_DOC = (_REPO_ROOT / "docs" / "architecture"
        / "af-native-api-contract.md").read_text(encoding="utf-8")

# AF 原生族前缀（Q09 工单裁决面）；/api/metrics 根与统计族另有
# metrics-dictionary.md，daily/providers 两端点钉在此。
_AF_NATIVE_PREFIXES = ("/admin/pools", "/admin/diagnostics", "/admin/upgrade", "/admin/oauth",
                       "/admin/quota", "/admin/config", "/admin/instance",
                       "/admin/prices", "/admin/costs", "/admin/network",
                       "/admin/engines/presets", "/admin/engines/scenes",
                       "/api/metrics/daily", "/api/metrics/providers",
                       "/api/metrics/costs")


def _extract_routes() -> dict[str, set[str]]:
    """do_GET/do_POST 方法体内的路由字面 → {路径: {方法集}}。

    提取规则：定位 `def do_GET(self):` / `def do_PUT(self):` /
    `def do_POST(self):` 起点到下一个同缩进 `def ` 的方法体；收集
    `path == "…"` 与 `path.startswith("…")` 字面，按 AF 原生族前缀过滤。
    `/pool/<name>/v1/*` 正则路由与 IF 槽位面不在本钉范围（各自契约源见
    af-native-api-contract.md 定位节）。"""
    out: dict[str, set[str]] = {}
    for method in ("GET", "PUT", "POST"):
        m = re.search(rf"^        def do_{method}\(self\):", _SERVER_SRC,
                      re.MULTILINE)
        assert m, f"do_{method} not found in server.py"
        body_start = m.end()
        nxt = re.search(r"^        def ", _SERVER_SRC[body_start:], re.MULTILINE)
        body = _SERVER_SRC[body_start:
                           body_start + (nxt.start() if nxt else len(_SERVER_SRC))]
        for lit in re.findall(r'path\s*(?:==\s*|\.startswith\()"([^"]+)"', body):
            if lit.startswith(_AF_NATIVE_PREFIXES):
                out.setdefault(lit, set()).add(method)
    return out


def _doc_rows() -> dict[str, str]:
    """契约文档表行 → {路径: 方法列}（首列 `路径` 反引号 + 第二列方法）。"""
    rows: dict[str, str] = {}
    for line in _DOC.splitlines():
        m = re.match(r"^\| `([^`]+)` \| ([A-Z+]+) \|", line)
        if m:
            rows[m.group(1)] = m.group(2)
    return rows


def _doc_key_for(path: str, doc: dict[str, str]) -> str | None:
    """源码字面 → 文档登载键：占位符形态（`<provider>`）剥除后与源码
    startswith 前缀互相覆盖即同端点。"""
    if path in doc:
        return path
    bare = re.sub(r"<[^>]+>", "", path)
    for p in doc:
        pbare = re.sub(r"<[^>]+>", "", p)
        if pbare == bare or pbare.startswith(bare) or bare.startswith(pbare):
            return p
    return None


class AfNativeContractTest(unittest.TestCase):
    def test_extraction_found_af_native_routes(self):
        # 提取器自检：AF 原生族确有路由在源码中（防提取规则静默失效）
        routes = _extract_routes()
        self.assertIn("/admin/pools", routes)
        self.assertIn("/admin/config/export", routes)
        self.assertGreaterEqual(len(routes), 20)

    def test_every_source_route_registered(self):
        # 防漏登：源码 AF 原生族路由逐一登载于契约文档
        routes, doc = _extract_routes(), _doc_rows()
        missing = sorted(p for p in routes if _doc_key_for(p, doc) is None)
        self.assertEqual(missing, [],
                         "AF 原生族端点未登载 af-native-api-contract.md："
                         f"{missing}（先改文档再合入）")

    def test_no_phantom_doc_rows(self):
        # 防陈旧：文档登载的 AF 原生族路径在源码中必须仍存在
        routes, doc = _extract_routes(), _doc_rows()
        # 文档行允许带占位符形态（/admin/oauth/login/<provider> vs 源码
        # startswith 前缀 "/admin/oauth/login/"）：路径前缀互相覆盖即算在场
        phantom = sorted(p for p in doc
                         if _doc_key_for(p, {r: "" for r in routes}) is None)
        self.assertEqual(phantom, [],
                         f"契约文档幽灵行（源码已无此端点）：{phantom}")

    def test_methods_match_source(self):
        # 方法列与源码分派一致（同路径新增方法未登载也红）
        routes, doc = _extract_routes(), _doc_rows()
        for path, methods in routes.items():
            key = _doc_key_for(path, doc)
            self.assertIsNotNone(key, f"{path} 未登载")
            got = set(doc[key].split("+"))
            self.assertEqual(got, methods,
                             f"{path} 方法列 {sorted(got)} ≠ 源码 {sorted(methods)}")


class HintContractRegistrationTest(unittest.TestCase):
    """A03 网关半边（0.1.69 Hint 首期）：af-native 契约 dry-run hint 节登载的
    动作白名单与 rule_id 必须与生产者枚举（pools_http）相等——契约↔生产者
    双向一致的网关侧检测（控制台侧可点击动作集合的另一半见 console 池页）。"""

    def test_registered_action_whitelist_equals_producer_enum(self):
        from atlasfabric_gateway import pools_http
        actions = tuple(re.findall(r"白名单= `([a-z_]+)`（唯一登记动作", _DOC))
        self.assertTrue(actions, "契约文档缺少动作白名单登载行")
        self.assertEqual(actions, pools_http.HINT_ACTION_WHITELIST)

    def test_registered_rule_id_equals_producer(self):
        from atlasfabric_gateway import pools_http
        m = re.search(r"`rule_id` 首期固定 `([a-z_.]+)`", _DOC)
        self.assertIsNotNone(m, "契约文档缺少 rule_id 登载")
        self.assertEqual(m.group(1), pools_http.HINT_RULE_LOCAL_NOT_READY)


class RsiContractRegistrationTest(unittest.TestCase):
    """0.1.74 P4（K12）：af-native 契约登记的 RSI 9 字段白名单必须与
    rsi_diagnostics.RSI_OUTPUT_FIELDS 双向严格一致。"""

    def test_registered_rsi_whitelist_equals_producer_fields(self):
        from atlasfabric_gateway import rsi_diagnostics
        m = re.search(
            r"输出白名单[^\n]*\n\s*((?:`[a-z_]+`(?:,\s*)?)+)",
            _DOC,
        )
        self.assertIsNotNone(m, "契约文档缺少 RSI 9 字段输出白名单登载行")
        doc_fields = tuple(re.findall(r"`([a-z_]+)`", m.group(1)))
        self.assertEqual(len(doc_fields), 9)
        self.assertEqual(doc_fields, rsi_diagnostics.RSI_OUTPUT_FIELDS)


if __name__ == "__main__":
    unittest.main()
