# _vendor — 纯 Python 依赖白名单树（D1 裁决，块7 O1）

随包装配的纯 Python（py3-none-any）wheel 解包树；来源 wheel sha256 记录于
`wheels-manifest.sha256`。禁止任何含原生二进制扩展（.so/.dylib/.pyd）的包进入
本树——`scripts/build-product.mjs` 审计断言守门（A01 单 tarball 双平台确定性）。

| 包 | 版本 | wheel sha256 |
|---|---|---|
| anyio | 4.16.0 | c66ae634e0b8228396b801741beb3294326d4b6102f7bba4041c0dfb58c29026 |
| certifi | 2026.11.20 | 7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f |
| h11 | 0.16.0 | 63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86 |
| httpcore | 1.0.9 | 2d400746a40668fc9dec9810239072b40b4484b640a8c38fd654a024c7a1bf55 |
| httpx | 0.29.0 | 6734dcf742ced6e8018e45d3f9f7728975b6b3e1085a24f3e2c056069d858bd1 |
| idna | 3.21 | 387ab0bbea1ee7a196ea5b24eb007bad0242cc3127fe96713939942bc9e720d7 |
| sniffio | 1.3.1 | 2f6da418d1f1e0fddd844478f41680e794e6051915791a034ff65e5f100525a2 |
