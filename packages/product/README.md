# @atlaswork/atlasfabric

AtlasFabric——本地 AI 推理工作站产品：一次 `npm install -g` 同时得到**有状态推理网关**与**完整控制台**。

> 当前为候选构建（`0.1.1-rc.*`），尚未发布 npm 公网；`0.1.1` 为正式首发保留号。本 README 随包分发，正式发布时须能独立引导用户完成安装、启动、第一条请求与安全卸载（详见 `docs/architecture/atlasfabric-0.1.1-product-delivery.md`）。

## 安装与启动

```sh
npm install -g @atlaswork/atlasfabric@<版本>
atlasfabric start   # 输出控制台地址与 agent 用的 API 基址
atlasfabric status  # 查看运行状态
atlasfabric stop    # 只停止本产品实例
atlasfabric doctor  # 只读诊断（平台/运行时/端口/数据根）
```

- 数据根默认 `~/.atlasfabric/`（可用 `ATLASFABRIC_HOME` 指定），与安装目录分离；安装不启动服务、不导入既有配置。
- 网关默认监听 `127.0.0.1:9200`；端口被占用时明确报错，不会改号或抢占。
- 支持平台：macOS (Apple silicon) 与 Linux x86_64（Ubuntu）；可选推理引擎与模型权重不是安装前提，缺失时网关与控制台仍可启动并说明缺什么。
- 卸载（`npm uninstall -g`）不删除 `~/.atlasfabric/`（配置、凭据、日志）与模型库。

## 许可

Apache-2.0。第三方组件清单随发行物分发。
