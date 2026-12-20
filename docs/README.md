# Arcadegent Docs

[简体中文] · [English](en/README.md) · [日本語](ja/README.md)

这里是公开仓库的文档入口。对外只公开两类文档：

- `guidings/`：面向使用和扩展的指南。
- `dev-details/`：已经落地或接近落地的工程细节。

实施计划、issue、历史草稿、数据链路细节、迁移材料和评测报告只作为本地归档，不进入公开文档入口。

## 从这里开始

[项目 README](../README.md) 说明安装、运行、部署和 API 入口。

## 使用与扩展

| 文档 | 内容 |
| --- | --- |
| [配置参考指南](./guidings/配置参考指南.md) | 后端 `.env`、前端 `.env.local`、`SESSION_STORAGE`、地图/语音密钥、插件与 MCP 完整配置参考 |
| [对外 Chat API 调用指南](./guidings/对外ChatAPI调用指南.md) | `/api/v1/chat` 外部开发者协议：DeepSeek Key BYOK 中转认证、`/models` 预检、同步/SSE 语义事件、Token 用量、幂等与错误码 |
| [部署与数据导入指南](./guidings/部署与数据导入指南.md) | `pnpm run supabase:init` 一键建表导入（云端/本地）、Docker Compose 与服务器部署、nearcade 公开数据更新 |
| [本地工具编写与注册指南](./guidings/内建工具清单编写指南.md) | 本地工具的代码注册、manifest、services、executor 与 `input_schema` 写法 |
| [插件编写与装配指南](./guidings/插件编写与装配指南.md) | 按插件协议编写业务插件的目录边界、配置/密钥规范、工具/资源写法与宿主接入 |
| [技能配置与扩展指南](./guidings/技能配置与扩展指南.md) | 技能格式、目录发现、按需读取与上下文隔离 |
| [评测系统启动与配置指南](./guidings/评测系统启动与配置指南.md) | 离线回归与在线评测的启动步骤、多模型与 judge 配置、全部配置项与默认值 |

## 工程细节

| 文档 | 内容 |
| --- | --- |
| [智能体地图结果渲染](./dev-details/智能体地图结果渲染.md) | 后端 artifacts 契约与前端地图渲染 |
| [前端聊天信息流与 UI 架构](./dev-details/前端聊天信息流与UI架构.md) | 单一信息流数组、SSE 折叠与交接、shadcn/Tailwind UI 约定 |
| [浏览器定位与逆地理编码](./dev-details/浏览器定位与逆地理编码.md) | 定位、逆地理与 Agent 上下文注入 |
| [会话运行生命周期与 SSE](./dev-details/会话运行生命周期与SSE.md) | run 的接受、取消、收尾与 SSE 回放/结束条件 |
| [会话加载性能优化](./dev-details/会话加载性能优化.md) | 会话列表/详情/删除的加载态、摘要搜索字段与数据库 select 投影 |
| [机厅查询 SQL 与检索性能优化](./dev-details/机厅查询SQL与检索性能优化.md) | 机厅目录生成列/触发器/复合与 trigram/GiST 索引、动态 SQL RPC 改写、地区 TTL 缓存与基准验证 |
| [ReAct 运行时核心逻辑](./dev-details/ReAct运行时核心逻辑.md) | 从 ReAct 出发讲解运行时：工具调用、artifact、多 agent、生命周期与领域注入、并发、SSE 事件 |
| [智能体上下文载荷设计](./dev-details/智能体上下文载荷设计.md) | Agent 上下文 payload 结构与约束 |
| [智能体上下文增量渲染与 KV Cache 优化](./dev-details/智能体上下文增量渲染与KVCache优化.md) | 静态前缀冻结、`ContextRenderer` 增量追加、子 Agent 状态 fork、工具输出瘦身与缓存命中率实测 |
| [动态工具注册实现说明](./dev-details/动态工具注册实现.md) | 代码注册、`LocalToolProvider`、插件装配与内建/MCP 工具注册链路 |
| [插件装配实现](./dev-details/插件装配实现.md) | 通用插件协议、静态安装流程、资源合并与密钥校验实现 |
| [技能资源目录支持](./dev-details/技能资源目录支持.md) | 技能资源目录能力与扩展边界 |
| [评测工作台架构与实现](./dev-details/评测工作台架构与实现.md) | 离线回归、在线评测、并发多模型、硬约束与 LLM judge、指标与报告 |

## 公开边界

以下内容不要写入公开文档或提交到仓库：

- 真实机厅数据、抓取产物、运行缓存、QA/评测报告和数据库导出。唯一例外是 [`datasets/arcades/`](../datasets/arcades/README.md) 中经脱敏、带来源署名并以 MPL-2.0 发布的合并数据集；更新它只能通过 `scripts/etl/merge_arcade_sources.py` 重新生成。
- 生产 `.env`、API key、Supabase service role key、地图服务密钥。
- 可反推出私有数据规模、抓取批次或生产库结构的细节。
- 计划草稿、issue 讨论、上线清单、临时调试输出、截图、浏览器 traces 和本机绝对路径。

如果必须描述数据链路，使用“兼容 JSONL 数据源”“私有数据目录”“数据库读模型”这类抽象表述；具体文件名、批次产物和导入脚本放在私有文档里。

## 文档维护约定

1. README 只保留用户真正需要的安装、运行、部署和排障信息。
2. 新增对外指南放入 `guidings/`。
3. 新增对外工程细节放入 `dev-details/`。
4. 含真实数据路径、抓取批次、数据库迁移、计划、issue 讨论或评测结果的材料只放本地归档。
