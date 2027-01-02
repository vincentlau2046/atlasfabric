#!/usr/bin/env node
// 产品候选包装配（实施计划 Task 6）：
//   ① console 构建 → packages/product/console/index.html
//   ② 双平台 python-build-standalone 运行时下载（SHA256 校验）+ 网关源拷贝 + VERSION
//   ③ 清 __pycache__/*.pyc
//   ④ npm pack 单一候选 tarball → .product-cache/atlasfabric-0.1.1-rc.1.tgz
//   ⑤ 白名单审计：tar 清单必含/禁含断言 + 自有源密钥形态扫描（命中即失败）
// 产物不入库（vendor/、console/、.product-cache/ 均已 gitignore）。
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { gunzipSync, gzipSync } from "node:zlib";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { ustarSplit } from "./ustar-split.mjs";

const require = createRequire(import.meta.url);
const { auditTarballEntries } = require("../packages/product/bin/lib.cjs");

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CACHE = path.join(ROOT, ".product-cache");
const PRODUCT = path.join(ROOT, "packages", "product");
const CONSOLE_WS = "@atlaswork/atlasfabric-console";
const PRODUCT_WS = "@atlaswork/atlasfabric";
const PY_TAG = "20261026";
const PY_VER = "3.11.18";
const RUNTIME_PREFIX = "atlasfabric-runtime";

const RUNTIMES = [
  {
    name: "darwin-arm64",
    url: `https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VER}+${PY_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz`,
    sha256: "f3e1cd83a7f1d70e58b0d69102c18bd6867d2f973068dc5cbfd5822e445c66df",
  },
  {
    name: "linux-x64",
    url: `https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VER}+${PY_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`,
    sha256: "17c4978a36c496dc53c08899ef8dad1ad2734f6325f08d6033a1e66419e0af26",
  },
  {
    name: "win32-x64",
    url: `https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VER}+${PY_TAG}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`,
    sha256: "67215a7bf1643e33d01b17ee3f1e91a8b0b39163746855ee02594bf0608f68b4",
  },
];

function sh(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, {
    cwd: opts.cwd ?? ROOT,
    stdio: ["ignore", opts.capture ? "pipe" : "inherit", "inherit"],
    encoding: "utf8",
  });
  if (r.status !== 0) {
    console.error(`FAILED: ${cmd} ${args.join(" ")} (exit ${r.status})`);
    process.exit(1);
  }
  return r.stdout ?? "";
}

function fail(msg) {
  console.error(`AUDIT FAIL: ${msg}`);
  process.exit(1);
}

// ---------- ① console 构建 ----------
sh("npm", ["run", "build", "-w", CONSOLE_WS]);
const distIndex = path.join(ROOT, "packages", "console", "dist", "index.html");
if (!fs.existsSync(distIndex)) fail("console 构建后缺 dist/index.html");
fs.mkdirSync(path.join(PRODUCT, "console"), { recursive: true });
fs.copyFileSync(distIndex, path.join(PRODUCT, "console", "index.html"));
console.error("[1/5] console/index.html 就位");

// ---------- ② 双平台运行时（打包裁定：携带原始 tar.gz——npm pack 丢符号链接，
// 首启由启动器 tar 解包到 <root>/runtime/ 完整还原；SHA256 在装配时校验） ----------
fs.mkdirSync(CACHE, { recursive: true });
const pkgVersion = JSON.parse(fs.readFileSync(path.join(PRODUCT, "package.json"), "utf8")).version;
for (const rt of RUNTIMES) {
  const tgz = path.join(CACHE, `${PY_TAG}-cpython-${PY_VER}-${rt.name}.tar.gz`);
  if (!fs.existsSync(tgz)) {
    console.error(`downloading ${rt.name} runtime...`);
    sh("curl", ["-fL", "--retry", "3", "-o", tgz, rt.url]);
  }
  const sha = createHash("sha256").update(fs.readFileSync(tgz)).digest("hex");
  if (sha !== rt.sha256) fail(`${rt.name} SHA256 不匹配：${sha}`);
  if (rt.name === "win32-x64") {
    // Phase 7 WIN1：构建时同步审计 Windows Python 运行时归档（零软链/穿越/保留名/大小写冲突 + 必含 python/python.exe）
    auditTarballEntries(tgz, {
      expectedSha256: rt.sha256,
      requireEntries: ["python/python.exe"],
      forbidLinks: true,
    });
  }
  const dest = path.join(PRODUCT, "vendor", `${RUNTIME_PREFIX}-${rt.name}`);
  fs.rmSync(dest, { recursive: true, force: true });
  fs.mkdirSync(dest, { recursive: true });
  fs.copyFileSync(tgz, path.join(dest, "python.tar.gz"));
  fs.cpSync(
    path.join(ROOT, "packages", "product", "gateway", "atlasfabric_gateway"),
    path.join(dest, "gateway", "atlasfabric_gateway"),
    { recursive: true },
  );
  // 块13 #11（R-O6-5 Mac 编译位）：托盘助手独立 staging——各平台仅入本平台
  // 运行时树（REV-O6-3 钉2：cpSync 全树会漏进对侧树）；**内容即锁**：
  // allowlist 引用而制品缺席=fail（防删源静默）、制品在=先验 regular file
  // （拒符号链接）+sha256 与白名单条目一致才落位（fail-fast 于 staging 点，
  // 与审计双保险）；制品在而无白名单条目=fail（防未审计原生入包）；staging
  // 保留 exec 位（审计断言面）。0.1.27：linux ELF 对称贡献（vince-pc 编译位）
  // 同机制双树双锁；allowKey 按 rt.name 树前缀锚定（双条目并存后 includes
  // 泛匹配会串树）。
  const contribDir = { "darwin-arm64": "macos", "linux-x64": "linux" }[rt.name];
  if (contribDir) {
    const helperSrc = path.join(ROOT, "contrib", contribDir, "af-tray-helper");
    const allowlistPath = path.join(ROOT, "scripts", "native-allowlist.json");
    const allow = fs.existsSync(allowlistPath)
      ? JSON.parse(fs.readFileSync(allowlistPath, "utf8")) : {};
    const allowKey = Object.keys(allow).find((k) => k.includes(`atlasfabric-runtime-${rt.name}/gateway/atlasfabric_gateway/_native/af-tray-helper`));
    if (fs.existsSync(helperSrc)) {
      if (!allowKey) fail(`contrib/${contribDir}/af-tray-helper 在场但 native-allowlist 无对应条目（未审计原生入包封门）`);
      const st = fs.lstatSync(helperSrc);
      if (!st.isFile()) fail("af-tray-helper 制品须 regular file（拒符号链接/目录）");
      const staged = createHash("sha256").update(fs.readFileSync(helperSrc)).digest("hex");
      if (staged !== allow[allowKey].sha256) fail(`af-tray-helper sha256 与白名单不符: ${staged}`);
      const helperDst = path.join(dest, "gateway", "atlasfabric_gateway", "_native", "af-tray-helper");
      fs.mkdirSync(path.dirname(helperDst), { recursive: true });
      fs.copyFileSync(helperSrc, helperDst);
      fs.chmodSync(helperDst, 0o755);
    } else if (allowKey) {
      fail(`native-allowlist 已引用 af-tray-helper 但 contrib/${contribDir} 制品缺席（编译位回退未收编）`);
    }
  }
  if (rt.name === "win32-x64") {
    // Phase 7 WIN3：Windows Go Supervisor PE 独立 staging（仅入 win32-x64 树 + 白名单 SHA-256 锁）
    const supSrc = path.join(ROOT, "contrib", "windows", "af-supervisor.exe");
    const supInfoSrc = path.join(ROOT, "contrib", "windows", "af-supervisor.exe.build-info.json");
    const allowlistPath = path.join(ROOT, "scripts", "native-allowlist.json");
    const allow = fs.existsSync(allowlistPath)
      ? JSON.parse(fs.readFileSync(allowlistPath, "utf8")) : {};
    const allowKey = "vendor/atlasfabric-runtime-win32-x64/supervisor/af-supervisor.exe";
    const allowEntry = allow[allowKey];
    if (fs.existsSync(supSrc)) {
      if (!allowEntry) fail("contrib/windows/af-supervisor.exe 在场但 native-allowlist 无对应条目（未审计 PE 封门）");
      if (!fs.lstatSync(supSrc).isFile()) fail("af-supervisor.exe 须 regular file");
      const stagedSha = createHash("sha256").update(fs.readFileSync(supSrc)).digest("hex");
      if (stagedSha !== allowEntry.sha256) fail(`af-supervisor.exe sha256 与白名单不符: ${stagedSha}`);
      const supDstDir = path.join(dest, "supervisor");
      fs.mkdirSync(supDstDir, { recursive: true });
      fs.copyFileSync(supSrc, path.join(supDstDir, "af-supervisor.exe"));
      if (fs.existsSync(supInfoSrc)) {
        fs.copyFileSync(supInfoSrc, path.join(supDstDir, "manifest.json"));
      }
    } else if (allowEntry) {
      fail("native-allowlist 已引用 af-supervisor.exe 但 contrib/windows/af-supervisor.exe 缺席");
    }
  }
  // 版本戳派生（0.1.1 缺陷修复）：vendored 网关 __version__ 与 package.json 同步，
  // 否则运行时 status/控制台显示陈旧版本串（0.1.1 实测漂移为 0.1.1rc1）。
  const initPy = path.join(dest, "gateway", "atlasfabric_gateway", "__init__.py");
  const initSrc = fs.readFileSync(initPy, "utf8");
  if (!/^__version__ = /m.test(initSrc)) fail(`缺 __version__ 行：${initPy}`);
  fs.writeFileSync(initPy, initSrc.replace(/^__version__ = .*$/m, `__version__ = ${JSON.stringify(pkgVersion)}`));
  fs.writeFileSync(
    path.join(dest, "VERSION"),
    // 确定性构建（M-A2）：不含时间戳字段——built_at 无消费方且破坏同内容同 sha。
    `${JSON.stringify({ python: PY_VER, tag: PY_TAG, sha256: rt.sha256 }, null, 2)}\n`,
  );
  console.error(`[2/5] runtime ${rt.name} 就位（tar.gz + sha256 ok）`);
}

// ---------- ③ 清缓存 ----------
sh("find", [path.join(PRODUCT, "vendor"), path.join(PRODUCT, "gateway"),
  "-name", "__pycache__", "-type", "d", "-exec", "rm", "-rf", "{}", "+"]);
sh("find", [path.join(PRODUCT, "vendor"), path.join(PRODUCT, "gateway"),
  "-name", "*.pyc", "-type", "f", "-delete"]);
console.error("[3/5] __pycache__ 已清");

// ---------- ④ npm pack ----------
// scoped 包文件名由 npm 决定（@atlaswork/atlasfabric → atlaswork-atlasfabric-<ver>.tgz），
// 从 --json 输出取实际文件名，不预设。
const packJson = sh("npm", ["pack", "--json", "--pack-destination", CACHE, "-w", PRODUCT_WS], { capture: true });
const packed = JSON.parse(packJson)[0];
if (!packed?.filename) fail(`无法从 npm pack 输出解析文件名：${packJson.slice(0, 200)}`);
let tgzPath = path.join(CACHE, packed.filename);
if (!fs.existsSync(tgzPath)) fail(`pack 后缺 ${tgzPath}`);

// ---------- ④½ 确定性重打（M-A2，0.1.4）----------
// npm pack 的 tar 内嵌 mtime/uid/gid/顺序 → 同内容不同 sha（0.1.3 工程注记①）。
// 解包后用自实现 ustar 重打：条目按路径排序、mtime/uid/gid 固定 0、目录 755、
// 文件保留源 mode、gzip mtime=0 → 同内容同 sha256，本地复建可与 release 原件比对。
function deterministicRepack(tgzIn) {
  const extractDir = path.join(CACHE, "repro-extract");
  fs.rmSync(extractDir, { recursive: true, force: true });
  fs.mkdirSync(extractDir, { recursive: true });
  sh("tar", ["-xzf", tgzIn, "-C", extractDir]);
  const rootDir = path.join(extractDir, "package");
  if (!fs.existsSync(rootDir)) fail("重打失败：包内无 package/ 顶层目录");

  const entries = []; // {rel, abs, isDir, mode}
  (function walk(dir) {
    for (const name of fs.readdirSync(dir).sort()) {
      if (name === "__pycache__") continue;
      const abs = path.join(dir, name);
      const rel = path.relative(extractDir, abs).split(path.sep).join("/");
      const st = fs.lstatSync(abs);
      if (st.isDirectory()) {
        entries.push({ rel, abs, isDir: true, mode: 0o755 });
        walk(abs);
      } else if (st.isFile()) {
        entries.push({ rel, abs, isDir: false, mode: st.mode & 0o7777 });
      } else {
        fail(`重打失败：非常规条目 ${rel}（symlink/device 不支持）`);
      }
    }
  })(rootDir);
  entries.sort((a, b) => (a.rel < b.rel ? -1 : a.rel > b.rel ? 1 : 0));

  function ustarHeader(rel, isDir, mode, size) {
    const buf = Buffer.alloc(512);
    // ustar name/prefix 拆分：name ≤100、prefix ≤155（总 ≤256）
    // 纯函数见 ./ustar-split.mjs（0.1.9 修复：旧窗口式查找会漏掉窗口外唯一
    // 合法切点——vendor 内嵌网关源新增 config_templates/ 即触发，回归测试
    // scripts/ustar-split.test.mjs 钉住）。
    const split = ustarSplit(rel);
    if (!split) fail(`路径过长无法 ustar 编码：${rel}`);
    const { prefix, name } = split;
    buf.write(name, 0, 100, "utf8");
    buf.write(mode.toString(8).padStart(6, "0") + " ", 100, 8, "utf8"); // mode（八进制——十进制写入会被读方按 8 进制误读）
    buf.write("0000000 ", 108, 8, "utf8"); // uid = 0
    buf.write("0000000 ", 116, 8, "utf8"); // gid = 0
    buf.write(size.toString(8).padStart(11, "0") + " ", 124, 12, "utf8"); // size
    buf.write("00000000000 ", 136, 12, "utf8"); // mtime = 0
    buf.write("        ", 148, 8, "utf8"); // checksum 占位空格
    buf.write(isDir ? "5" : "0", 156, 1, "utf8"); // typeflag
    buf.write("ustar", 257, 6, "utf8");
    buf.write("00", 263, 2, "utf8");
    buf.write(prefix, 345, 155, "utf8");
    let sum = 0;
    for (const b of buf) sum += b;
    buf.write(sum.toString(8).padStart(6, "0") + "\0 ", 148, 8, "utf8");
    return buf;
  }

  const chunks = [];
  for (const e of entries) {
    chunks.push(ustarHeader(e.rel, e.isDir, e.mode, e.isDir ? 0 : fs.statSync(e.abs).size));
    if (!e.isDir) {
      const content = fs.readFileSync(e.abs);
      chunks.push(content);
      const pad = (512 - (content.length % 512)) % 512;
      if (pad) chunks.push(Buffer.alloc(pad));
    }
  }
  chunks.push(Buffer.alloc(1024)); // 结束双零块

  const gz = zlibGzipSync(Buffer.concat(chunks));
  fs.writeFileSync(tgzIn, gz);
}
function zlibGzipSync(input) {
  const gz = gzipSync(input, { mtime: 0 });
  gz[9] = 0x03; // gzip OS 字节跨平台归一（unix）——0.1.15 双端验收实证：tar 层
  // 逐字节一致而 tgz 差 1 字节（darwin 0x13 / linux 0x03，PR #85 处置裁决 B）
  return gz;
}

// ---------- ④¾ 跨读取器回读门禁（0.1.4 终审 Critical）----------
// npm 本地安装会规整权限——安装通过 ≠ 原件正确。用独立最小 ustar 读取器
// （只读，与写路径零共享代码）回读：头字段严格八进制、逐头 checksum、
// 目录遍历位、CLI 执行位、条目全集与 tar -tzf 对账。任一不符即构建失败。
function verifyTarballReadback(tgzPath) {
  const raw = gunzipSync(fs.readFileSync(tgzPath));
  const names = [];
  let sawCli = false;
  for (let off = 0; off + 512 <= raw.length; ) {
    const block = raw.subarray(off, off + 512);
    if (block.every((b) => b === 0)) break; // 结束零块
    const name = block.subarray(0, 100).toString("utf8").replace(/\0.*$/, "");
    const prefix = block.subarray(345, 500).toString("utf8").replace(/\0.*$/, "");
    const oct = (start, len, field) => {
      const s = block.subarray(start, start + len).toString("utf8").replace(/[\0 ]+$/, "");
      if (!/^[0-7]+$/.test(s)) fail(`回读门禁：${name || "?"} 头 ${field} 非八进制：${JSON.stringify(s)}`);
      return parseInt(s, 8);
    };
    const mode = oct(100, 8, "mode");
    oct(108, 8, "uid");
    oct(116, 8, "gid");
    const size = oct(124, 12, "size");
    const typeflag = block.subarray(156, 157).toString("utf8");
    if (typeflag !== "5" && typeflag !== "0") fail(`回读门禁：${name} 非常规 typeflag ${JSON.stringify(typeflag)}`);
    // checksum 复核：签署时 148-156 为空格，其余字节 + 空格求和
    const chk = oct(148, 8, "checksum");
    let sum = 0;
    for (let i = 0; i < 512; i++) sum += i >= 148 && i < 156 ? 0x20 : block[i];
    if (sum !== chk) fail(`回读门禁：${name} checksum 不符（算得 ${sum.toString(8)}，头记 ${chk.toString(8)}）`);
    const full = prefix ? `${prefix}/${name}` : name;
    names.push(full.replace(/\/$/, ""));
    if (typeflag === "5") {
      if (!(mode & 0o100)) fail(`回读门禁：目录 ${full} 缺遍历位（mode=${mode.toString(8)}）`);
    } else {
      if (full === "package/bin/atlasfabric.cjs") {
        if (!(mode & 0o111)) fail(`回读门禁：CLI ${full} 缺执行位（mode=${mode.toString(8)}）`);
        sawCli = true;
      }
      off += 512 + Math.ceil(size / 512) * 512;
      continue;
    }
    off += 512;
  }
  const listed = sh("tar", ["-tzf", tgzPath], { capture: true })
    .split("\n").filter(Boolean).map((n) => n.replace(/\/$/, "")).sort();
  const mine = names.slice().sort();
  if (mine.join("\n") !== listed.join("\n")) fail("回读门禁：自实现读取器与 tar -tzf 条目全集不一致");
  if (!sawCli) fail("回读门禁：未读到 CLI 条目 package/bin/atlasfabric.cjs");
}

deterministicRepack(tgzPath);
verifyTarballReadback(tgzPath);
console.error("[4½/5] 确定性重打完成（排序 + mtime/uid/gid=0 + gzip mtime=0）+ 回读门禁通过");

// ---------- ⑤ 白名单审计 ----------
const entries = sh("tar", ["-tzf", tgzPath], { capture: true }).split("\n").filter(Boolean);
const mustHave = [
  "package/bin/atlasfabric.cjs",
  "package/bin/lib.cjs",
  "package/console/index.html",
  `package/vendor/${RUNTIME_PREFIX}-darwin-arm64/python.tar.gz`,
  `package/vendor/${RUNTIME_PREFIX}-linux-x64/python.tar.gz`,
  `package/vendor/${RUNTIME_PREFIX}-win32-x64/python.tar.gz`,
  "package/vendor/atlasfabric-runtime-darwin-arm64/gateway/atlasfabric_gateway/server.py",
  "package/vendor/atlasfabric-runtime-linux-x64/gateway/atlasfabric_gateway/server.py",
  "package/vendor/atlasfabric-runtime-win32-x64/gateway/atlasfabric_gateway/server.py",
  "package/vendor/atlasfabric-runtime-darwin-arm64/gateway/atlasfabric_gateway/__init__.py",
  "package/vendor/atlasfabric-runtime-linux-x64/gateway/atlasfabric_gateway/__init__.py",
  "package/vendor/atlasfabric-runtime-win32-x64/gateway/atlasfabric_gateway/__init__.py",
  "package/vendor/atlasfabric-runtime-win32-x64/supervisor/af-supervisor.exe",
];
for (const m of mustHave) {
  if (!entries.includes(m)) fail(`tar 缺必需条目 ${m}`);
}
// 版本戳审计：vendored __init__.py 必须与 package.json 版本一致
for (const rt of ["darwin-arm64", "linux-x64", "win32-x64"]) {
  const initTxt = sh("tar", ["-xzOf", tgzPath, `package/vendor/atlasfabric-runtime-${rt}/gateway/atlasfabric_gateway/__init__.py`], { capture: true });
  if (!initTxt.includes(`__version__ = ${JSON.stringify(pkgVersion)}`)) {
    fail(`vendored __version__ 未同步为 ${pkgVersion}（${rt}）`);
  }
}
const banned = [/node_modules\//, /\.state\.db/, /\.pem($|\.)/];
const pemBan = banned[2];
// 块7 O1（D1 裁决）：gateway 源树禁原生二进制扩展——随包依赖限纯 Python
//（py3-none-any），任何 .so/.dylib/.pyd 入树即构建失败（A01 单 tarball 确定性守门）。
const nativeExt = /\.(so|dylib|pyd)$/;
// 块7 O1 S2 处置：S1 供应商树 certifi/cacert.pem = 公共 Mozilla CA 信任库
//（无私钥，https 上游校验必需件）——_vendor 面豁免 .pem 禁（key 形态扫描
// 仍全量覆盖 gateway 源树；非 _vendor 的 .pem 禁令不变）。
const vendorPem = /atlasfabric_gateway\/_vendor\/.*\.pem($|\.)/;
for (const e of entries) {
  if (e.includes("atlasfabric_gateway/") && nativeExt.test(e)) {
    fail(`tar 含 gateway 原生二进制扩展（D1 红线）: ${e}`);
  }
  for (const b of banned) {
    if (b === pemBan && vendorPem.test(e)) continue;
    if (b.test(e)) fail(`tar 含禁入条目 ${e}`);
  }
}
// 块12 O6（REV-O6-3 钉3，Mac 方案评审）：原生二进制 magic-byte 审计——
// 扫 staging 树文件头（Mach-O 双字节序+fat/ELF/PE），非白名单原生即败。
// N-O6-1「无扩展名原生后门」当块封死：nativeExt 按扩展名只拦
// .so/.dylib/.pyd，拦不住无扩展名 Mach-O/ELF（R-O6-1 助手制品形态）。
// 白名单=唯一事实源 scripts/native-allowlist.json（{staging 相对路径:
// sha256hex}）；文件缺席=空白名单——本块（#106）任何原生 magic 即败；
// 工件 PR 填条目（binary+checksum 同放 contrib/，独立 staging 仅入
// darwin 树——cpSync 全树拷贝会把它带进 linux 运行时树，REV-O6-3 钉2）。
const NATIVE_ALLOWLIST_PATH = path.join(ROOT, "scripts", "native-allowlist.json");
const nativeAllowlist = fs.existsSync(NATIVE_ALLOWLIST_PATH)
  ? JSON.parse(fs.readFileSync(NATIVE_ALLOWLIST_PATH, "utf8"))
  : {};
const NATIVE_MAGIC = new Set([
  "feedface", "cefaedfe", // Mach-O 32（双字节序）
  "feedfacf", "cffaedfe", // Mach-O 64（双字节序）
  "cafebabe", "bebafeca", // Mach-O universal/fat
  "7f454c46",             // ELF
  "4d5a",                 // PE（MZ）
]);
function* walkAll(p) {
  const st = fs.lstatSync(p);
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(p)) yield* walkAll(path.join(p, name));
  } else if (st.isFile()) {
    yield p;
  }
}
for (const f of walkAll(PRODUCT)) {
  const fd = fs.openSync(f, "r");
  let head;
  try {
    head = Buffer.alloc(4);
    fs.readSync(fd, head, 0, 4, 0);
  } finally {
    fs.closeSync(fd);
  }
  const hex4 = head.toString("hex");
  const hex2 = head.subarray(0, 2).toString("hex");
  if (!NATIVE_MAGIC.has(hex4) && hex2 !== "4d5a") continue;
  const rel = path.relative(PRODUCT, f);
  const entry = nativeAllowlist[rel];
  if (!entry) fail(`staging 含非白名单原生二进制（magic-byte，N-O6-1 封门）: ${rel}`);
  // 块13 #11-schema + Phase 7 WIN1：条目={sha256, platform, format}；platform ↔ staging 运行
  // 时树路径交叉断言；format ↔ 文件头 magic 交叉断言（macho|elf|pe）；sha256 锁。
  if (typeof entry !== "object" || entry === null ||
      typeof entry.sha256 !== "string" || typeof entry.platform !== "string" ||
      typeof entry.format !== "string")
    fail(`白名单条目 schema 不合（须 {sha256, platform, format}）: ${rel}`);
  const rtDir = `vendor/${RUNTIME_PREFIX}-${entry.platform}`;
  if (!rel.split(path.sep).join("/").includes(rtDir))
    fail(`白名单条目 platform 与 staging 路径不符: ${rel}（platform=${entry.platform}，期望含 ${rtDir}）`);
  if (entry.format === "macho" &&
      !["feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca"].includes(hex4))
    fail(`白名单条目 format=macho 与文件头不符: ${rel}`);
  if (entry.format === "elf" && hex4 !== "7f454c46")
    fail(`白名单条目 format=elf 与文件头不符: ${rel}`);
  if (entry.format === "pe" && hex2 !== "4d5a")
    fail(`白名单条目 format=pe 与文件头不符: ${rel}`);
  if (!["macho", "elf", "pe"].includes(entry.format))
    fail(`白名单条目 format 须 macho|elf|pe: ${rel}`);
  const actualNative = createHash("sha256").update(fs.readFileSync(f)).digest("hex");
  if (actualNative !== entry.sha256) fail(`原生二进制 sha256 与白名单不符: ${rel}`);
  if (entry.format !== "pe" && !(fs.statSync(f).mode & 0o111))
    fail(`白名单原生二进制缺 exec 位（静默丢 mode 封门）: ${rel}`);
}
// 密钥形态扫描（自有源：bin/gateway/console/README/CHANGELOG——不含 vendored python）
const scanDirs = ["bin", "gateway", "console"].map((d) => path.join(PRODUCT, d));
const scanFiles = ["README.md", "CHANGELOG.md"].map((d) => path.join(PRODUCT, d));
const keyShape = /sk-[A-Za-z0-9]{20,}/;
function* walk(p) {
  const st = fs.statSync(p);
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(p)) yield* walk(path.join(p, name));
  } else if (st.isFile() && st.size < 2_000_000) {
    yield p;
  }
}
for (const p of [...scanDirs, ...scanFiles]) {
  if (!fs.existsSync(p)) continue;
  for (const f of walk(p)) {
    let text;
    try {
      text = fs.readFileSync(f, "utf8");
    } catch {
      continue; // 二进制跳过
    }
    if (keyShape.test(text)) fail(`密钥形态命中：${path.relative(ROOT, f)}`);
  }
}
const bytes = fs.statSync(tgzPath).size;
const finalSha = createHash("sha256").update(fs.readFileSync(tgzPath)).digest("hex");
fs.writeFileSync(`${tgzPath}.sha256`, `${finalSha}  ${path.basename(tgzPath)}\n`);
console.error(`[5/5] 审计通过`);
console.error(`tarball: ${tgzPath}`);
console.error(`sha256: ${finalSha}`);
console.error(`bytes: ${bytes}`);
