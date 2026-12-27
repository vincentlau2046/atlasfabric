# 本地推理首期评审台账

| 项目 | 记录 |
| --- | --- |
| v0.1 评审对象 | 方案 `b400323dcea44230b54aae943b6049345a2893ee`，基线 `3e98d0880301bdfd9b41bd4c02f871ccaca8e883`。 |
| Mac 交接面 | v0.1 通过，建议 Mac 锁恢复以 PID 和启动时间双核；P2 前登记二进制来源、版本和摘要。[Mac 评审票](https://github.com/vincentlau2046/atlasfabric/pull/249#issuecomment-8114676133) |
| Linux 整体层 | v0.1 通过，建议存量模型证据、宿主 flock、区分候选策略、环境台账及扩展契约出处。[Linux 评审票](https://github.com/vincentlau2046/atlasfabric/pull/249#issuecomment-8114777606) |
| 共同范围 | 双端 LLM、Linux 只读 RSI、Embedding/Rerank 分类与防串、两个真实引擎拟复用现有生命周期，存量并存。E01/E02 单独评审。 |
| v0.2 架构基线 | `088888da6699e404d9211f3c35dcb2e1ec853a03`。L1 分 Mac、Linux，Windows 为 Linux 分支的未来扩展。其余层按 [项目架构](../../architecture/overview.md) 使用统一契约。 |
| v0.2 双端审批 | 待同 HEAD 增量审查。独立 Mac 补充评审的五项问题已纳入修订，待核对关闭。 |
| 实施、测试、发布 | 本轮仅文档与只读环境核对。待裁决和唯一主写端确认后开实现线，按 P1–P4 送审。 |

## v0.2 评审意见处理

| 意见 | 处理 |
| --- | --- |
| Mac M1/M2 | P1 确定 Mac 统一内存预算账本与 PID/系统启动时间校验；P2/M01 加入二进制与模型交接硬前置。 |
| Linux L1/L2 | P2 对旧 Docker/NInfer 也记录模型证据，保留旧路由语义；P1 使用持久文件 flock，K04 验 SIGKILL 后可拿锁及存活引擎继续阻止发射。 |
| Linux L3/L4/L5 | P3 分开受管任务过滤与存量双协议规则；P2/L01 链接实查的 Linux 环境与未验兼容项；E01/E02 明示启用前裁定 API 事实源。 |
| 独立复核 I1/I2 | §4/K10 明确同根恢复旧配置与包状态，轮换账本/租约；P1/K03/M03/L03 覆盖旧入口归属与 stop 失败保留状态。 |
| 独立复核 I3/I4 | P2/M01 固定 Mac 正式条目与预置资产契约；P3/K07–K09 增裸名、显式本地和池的零出站回归。 |
| 独立复核 I5 与建议 | K01 加固定端口、桩进程与容器名隔离预检；K06 覆盖包状态中断；清单按 ID 加入口、证据及终态字段。 |

[实施方案](plan.md) · [双端验收](acceptance.md)
