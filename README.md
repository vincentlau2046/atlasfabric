# AtlasFabric

AtlasFabric 是面向 Mac 和 Linux 的**有状态推理网关与控制台**。一个 npm 产品提供统一模型入口，连接本机模型、外部推理服务和云端模型。控制台包含网关总览、路由池组、本地推理、云端接入、用量观测和系统设置。

AtlasFabric 在 [InferFabric](https://github.com/vincentlau2046/InferFabric) 的推理能力和使用习惯上演进，作为独立产品安装和运行。

## 安装与启动

使用 Node.js 22 或更新版本。当前产品支持 macOS Apple Silicon 和 Linux x86_64。

```sh
npm install -g @atlaswork/atlasfabric
atlasfabric start
atlasfabric status
atlasfabric doctor
```

控制台默认在 [127.0.0.1:9200](http://127.0.0.1:9200/)，推理 API 的默认基址为 [127.0.0.1:9200/v1](http://127.0.0.1:9200/v1)。配置、凭据和运行记录默认位于 `~/.atlasfabric/`。Mac 和 Linux 各自管理本机资源。连接云端、外部端点或配置本机引擎后，可从控制台核对模型是否可用及请求的实际落点。

## 架构

[项目架构方案](docs/architecture/overview.md)按六层展开。自底向上是宿主与资产、平台与隔离、引擎与上游适配、模型与路由、网关应用服务、接口与体验。

平台差异在平台层展开，当前分为 **Mac** 与 **Linux**。Windows 暂列在 Linux 分支的未来扩展项。网关、协议、云端接入、路由池和本地推理使用统一的上层契约。

- [API 契约](docs/architecture/af-native-api-contract.md)和[配置生效规则](docs/architecture/config-domain-effect-matrix.md)
- [部署平台与制品验收](docs/architecture/e2e-platform-split.md)
- [协作与开发命令](CLAUDE.md)和[发布记录](CHANGELOG.md)

## 仓库布局

| 目录 | 内容 |
| --- | --- |
| [packages/product](packages/product) | 发布到 npm 的 `@atlaswork/atlasfabric`，包括启动器、Python 网关和随包构建的控制台与运行时 |
| [packages/console](packages/console) | React、TypeScript 与 Vite 构建的控制台应用 |
| [packages/atlasfabric](packages/atlasfabric) | 内部 UI 库 `@atlaswork/ui-kit`，包含设计 token 和可复用组件 |
| [api-spec](api-spec) | OpenAPI 快照与客户端类型来源 |
| [scripts](scripts) | 产品构建、验收与发布辅助 |
| [docs](docs) | 架构、域契约与实施记录 |

## 许可

[Apache License 2.0](LICENSE)
