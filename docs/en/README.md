# Arcadegent Documentation

[简体中文](../README.md) · English · [日本語](../ja/README.md)

This is the public documentation index. It contains two categories:

- [Guides](guidings/): usage and extension guides.
- [Engineering details](dev-details/): implemented or near-complete engineering details.

See the [project README](../../README.md) for installation, running, deployment, and API entry points.

## Usage and extension

| Document | Description |
| --- | --- |
| [Configuration Reference Guide](guidings/配置参考指南.md) | Backend `.env`, frontend `.env.local`, `SESSION_STORAGE`, map/speech keys, plugins, and MCP servers |
| [Deployment and Data Import Guide](guidings/部署与数据导入指南.md) | One-command `pnpm run supabase:init` (remote/local), Docker Compose and server deployment, and nearcade open seed updates |
| [Local Tool Writing and Registration Guide](guidings/内建工具清单编写指南.md) | Code registration with `ToolSpec`, the manifest fallback, services, executors, and `input_schema` rules |
| [Plugin Authoring and Assembly Guide](guidings/插件编写与装配指南.md) | Plugin protocol, directory boundaries, configuration and secret rules, tools/resources, and host integration |
| [Skill Configuration and Extension Guide](guidings/技能配置与扩展指南.md) | Skill format, discovery, on-demand reading, and context isolation |
| [Evaluation System Setup and Configuration](guidings/评测系统启动与配置指南.md) | Starting offline regression and online evaluation, multi-model and judge setup, every setting and its default |

## Engineering details

| Document | Description |
| --- | --- |
| [Rendering Agent Map Results](dev-details/智能体地图结果渲染.md) | Backend artifact contract and frontend map rendering |
| [Frontend Chat Feed and UI Architecture](dev-details/前端聊天信息流与UI架构.md) | Single feed array, SSE folding and handoff, shadcn/Tailwind UI conventions |
| [Browser Geolocation and Reverse Geocoding](dev-details/浏览器定位与逆地理编码.md) | Geolocation, reverse geocoding, and Agent context injection |
| [Session Run Lifecycle and SSE](dev-details/会话运行生命周期与SSE.md) | Accepting, cancelling, and finishing runs; SSE replay and termination |
| [Session Loading Performance](dev-details/会话加载性能优化.md) | Loading states and database select projection for session list, detail and delete |
| [ReAct Runtime Core Logic](dev-details/ReAct运行时核心逻辑.md) | The runtime from ReAct up: tool calls, artifacts, multiple agents, lifecycle and domain injection, concurrency, SSE events |
| [Agent Context Payload Design](dev-details/智能体上下文载荷设计.md) | Agent context payload structure and constraints |
| [Dynamic Tool Registration: Implementation Notes](dev-details/动态工具注册实现.md) | Code registration, `LocalToolProvider`, plugin assembly, and built-in/MCP tool registration flow |
| [Plugin Assembly Implementation](dev-details/插件装配实现.md) | Generic plugin protocol, static installation flow, resource merging, and secret validation |
| [Skill Resource Directory Support](dev-details/技能资源目录支持.md) | Skill resource-directory capabilities and extension boundaries |
| [Evaluation Workbench: Architecture and Implementation](dev-details/评测工作台架构与实现.md) | Offline regression, online evaluation, concurrent multi-model runs, hard checks and LLM judge, metrics and reports |

## Public documentation boundary

Do not publish or commit real arcade data, scraping outputs, runtime caches, QA/evaluation reports, database exports, production .env files, API keys, Supabase service-role keys, map-service keys, private data paths, temporary issue discussions, or local absolute paths. The only exception is the merged dataset in [datasets/arcades/](../../datasets/arcades/README.md), which is desensitized, attributed, and published under MPL-2.0; update it only by regenerating with `scripts/etl/merge_arcade_sources.py`.

Describe data paths using general terms such as “JSONL-compatible data source,” “private data directory,” and “database read model.” Keep specific filenames, batch outputs, and import scripts in local documentation.
