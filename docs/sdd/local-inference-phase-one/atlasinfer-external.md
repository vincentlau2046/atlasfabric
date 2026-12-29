# Linux AtlasInfer 容器接入与网关实测

2026-12-29 · [本地推理首期方案](plan.md) · [平台台账](../../platform-requirements.md#atlasinfer-首期环境前置核对)

## 已验证的边界

Linux 本机使用 Docker 管理 AtlasInfer 容器。AtlasFabric 网关在独立根将回环端点登记为默认外部上游。普通请求及流式响应已经通过同一真实模型。当前工作限于外部上游的接入和验证，保留 #256 对宿主事实、身份及租约的所有权。没有修改内置默认引擎、能力包、现有配置或 npm 版本。

| 项目 | 本次条件与结果 |
|---|---|
| 网关 | AtlasFabric 0.1.69，main 的 `4ca22b06de32b0f491039f3071fe9e3e1e627879`，Python 3.11 源码入口，独立数据根。 |
| 镜像 | AtlasInfer 0.3.0，本机 OCI 索引 `sha256:fe333b62b3fcbed6ca33c387ace5feb574b4e777262037f0546875ee52f4c966`。按 ID 启动，未发布远程镜像。镜像的 ORIGIN.json 记录版本，底层程序报告 untagged+unknown，不能单凭版本串核验身份。 |
| 模型 | Qwen4-35B-A3B，NVFP4 文本制品与 BF16 n-gram 表，均通过 SHA-256 核验。只读挂载，独立可写缓存，单张 RTX 5090 D，非 root，24 GiB 宿主内存限额，32K 上下文，8 槽。 |
| 本机端口 | 容器 8080 和 8081 各映射到回环地址，测试使用 18990 和 18991，网关 19200。所有测试实例均已停止。 |
| 就绪 | 数据面 GET /readyz 返回 ready，GET /v1/models 包含目标模型。管理面 GET /v1/status 记录 L0_ACTIVE、目标模型、0 活跃和 0 排队、swap 增量 0。 |
| 协议 | 直连及网关各验证 POST /v1/chat/completions 和 POST /v1/messages 的普通、SSE 请求。8 项通过，核对指定数字和流终止标记。网关无凭据请求返回 401。 |
| 失败与修正 | 首次配置使用旧式键，网关启动时迁移导致校验端读取失败。接入工具改为秘密文件与引用分离，并在发送凭据前核对 /api/status 的数据根。新根重测通过。 |

[AtlasInfer 对应源码](https://github.com/vincentlau2046/AtlasInfer/tree/e736c065fabab2f63761a6661e66d18c904e6063)提供启动器、接入工具和[复测记录](https://github.com/vincentlau2046/AtlasInfer/blob/e736c065fabab2f63761a6661e66d18c904e6063/docs/qwen4-validation.md)。本次确认单机连通性和协议。未验证安装包、双机一致性、受管启停、跨根互斥、稳定别名、运行代、RSI 或卸载回退。[双端验收表](acceptance.md)保持原状态。

## 复测步骤

在 AtlasInfer 目录按其部署说明准备权重、运行镜像和 Python 3.11。使用空闲端口及新的数据根，避开现有实例。以下命令对应源码验证，AF_SRC 指向上述 AtlasFabric 提交的路径。

```bash
export ATLASINFER_DATA_PORT=18990 ATLASINFER_ADMIN_PORT=18991
export ATLASINFER_CONTAINER_NAME=atlasinfer-check
export ATLASINFER_CACHE_DIR="$(mktemp -d)"
./scripts/qwen4-35b.sh
```

在另一终端等待数据口就绪，再生成只供本轮使用的配置。外部上游绑定为 `http://127.0.0.1:18990`，不加 /v1。管理口不参与请求路由。启动后保留当前终端。

```bash
export AF_ROOT="$(mktemp -d)/gateway"
python3.11 scripts/atlasfabric.py direct --data-port 18990
python3.11 scripts/atlasfabric.py init --root "$AF_ROOT" --data-port 18990
PYTHONPATH="$AF_SRC/packages/product/gateway" python3.11 -m atlasfabric_gateway start \
  --root "$AF_ROOT" --host 127.0.0.1 --port 19200
```

在第三个终端将 AF_ROOT 设为上一步实际使用的独立根，执行以下检查。

```bash
python3.11 scripts/atlasfabric.py check --root "$AF_ROOT" --gateway-port 19200
```

结束后停止本次网关和容器，妥善处理本轮缓存和临时凭据。独立根只供此次验证，不覆盖常用根。

## #256 合入后的建议

1. 沿用 P1 宿主事实、锁、身份及租约，满足 Linux x86_64、单卡兼容性、镜像摘要和资产校验的新部署，优先推荐 AtlasInfer 容器。保留 Mac Metal 方案、用户显式引擎和既有路由。缺项时展示原因，不自动下载或替换已有服务。
2. 新增受管适配前核对镜像仓库摘要与本机实际加载的制品，验证运行代、端口归属和目标模型。只有数据面模型和就绪证据同时匹配才允许路由。管理口掉线只降低诊断能力。
3. 在独立实例上按 L01–L04 和 K 系列用例验证跨根隔离、稳定别名、权限、只读诊断、失败回收和回退。真实服务通过一次代理请求不能替代这些验收。
