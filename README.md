# BestFinance

面向团队的 AI 财务工作平台。基于 QwenPaw 扩展多用户 Hub，将对话式智能体、管理员分配的 Skills 与确定性财务工具放在同一入口中。

本仓库保存当前 Ubuntu 部署的维护源码。它不是旧财务平台的前端镜像，也不是运行数据备份。初始化同步日期：2026-10-12。

## 主要功能

- **多用户工作台**：登录、个人会话、任务与工作空间管理。
- **管理员管理**：用户管理、智能体创建与分配、Skill 导入与分配；用户使用已获授权的资源。
- **智能体对话**：对接模型 API 和外部智能体，支持工具调用、会话流式输出与 Skill 执行。第三方服务仍需单独授权。
- **模型接入**：包含 OpenAI 兼容接口及 DeepSeek、阶跃星辰等适配；具体模型可用性以服务商接口和平台验证结果为准。
- **应收核销极速版**：独立 API 与 Worker 执行智云取数、核销判断、工作簿写入和回读校验；平台提供材料、日期进度、挂账与结果查看入口。

聊天 Skill 与固定核销工具是两种执行入口。两者都有源码，不能仅因名称相同就假定其已安装版本、运行环境或发布状态一致。

## 架构

```mermaid
flowchart TD
    Browser[浏览器 · console-finance] --> Hub[BestFinance Hub · 身份与权限]
    Hub --> Runtime[个人运行环境 · 智能体对话]
    Runtime --> Model[模型 API / 第三方智能体]
    Runtime --> Skills[管理员分配的 Skills]
    Hub -->|短期签名身份| AR[应收核销 API]
    AR --> DB[(核销数据库)]
    Worker[应收核销 Worker] --> DB
    Worker --> Zhiyun[智云接口]
    Worker --> Files[用户材料与任务结果]
```

Hub 的账号与配置存储、个人会话/工作空间，以及核销数据库和材料分别管理。固定核销入口不依赖启动聊天智能体，也不调用已退役的旧平台登录页面。

## 目录

| 路径 | 内容 |
| --- | --- |
| `source/qwenpaw/` | Hub、运行环境、模型适配、智能体及工具接口 |
| `source/qwenpawmail_mcp/` | 随后端一起提供的邮件 MCP 包 |
| `source/console-finance/` | 唯一维护的前端源码：React、TypeScript、Vite |
| `source/ar-fast/` | 核销 API、Worker、测试与固定业务引擎 |
| `source/ar-fast/vendor/financial-core/` | 核销业务代码和数据库迁移 |
| `source/finance-skills/` | 当前 Skill 源码快照，包含本次同步时的本地修改 |
| `source/tests/` | Hub 与集成回归测试 |
| `bin/build-console` | 当前 Ubuntu 部署使用的固定前端构建入口 |
| `docs/deployment.md` | 部署配置、服务边界和发布步骤 |

`source/finance-skills` 在此仓库中是普通源码目录，不依赖 Git 子模块，也不会随上游仓库自动更新。其上游为 [finance-skills](https://gitee.com/Lee157/finance-skills)。

## 开发环境

推荐 Ubuntu、Python 3.12、Node.js 22 和 npm。Hub 本地运行环境可能需要 Linux 沙箱依赖；Docker 运行模式需要单独配置 Docker 和镜像。正式核销部署使用独立 PostgreSQL，并需要可访问智云的网络及授权。

```bash
git clone https://github.com/ErenYeager2002/BestFinance.git
cd BestFinance
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e './source[hub]'
cd source/console-finance
npm ci
```

后端包保留上游名称 `qwenpaw`。不要再安装 PyPI 同名发行版覆盖本仓库的定制代码。`requirements-hub-pinned.txt` 是历史环境记录，包含上游包名，不作为本次源码安装命令。

### 前端开发与构建

在 `source/console-finance` 中执行 `npm run dev` 启动 Vite。前端开发服务器不等于完整平台，仍需对应的 Hub 与核销服务。

当前生产构建由 `bin/build-console` 完成：指定页面回归、生产 TypeScript 检查、Vite 打包、样式验证、压缩和入口体积检查。脚本固定了现有 Ubuntu 路径与服务用户，在该部署机上由 `lee` 执行：

```bash
/home/lee/bestfinance/bin/build-console
```

其他环境需先调整该脚本中的 `frontend`、`node` 和服务用户校验。构建产物为 `source/console-finance/dist/`，由发布流程复制到运行包的 `qwenpaw/console/`。不要创建第二套 `source/console` 源码。

### Hub 启动

在已安装本仓库包、已构建并安装静态资源的环境中：

```bash
qwenpaw hub --host 127.0.0.1 --port 18000 --config /path/to/hub.yaml
```

最小配置结构：

```yaml
version: 1
runtime:
  provisioner: local
```

通过本机入口完成首次管理员初始化，再配置模型连接、智能体、Skill 与用户分配。不要把未初始化的服务直接暴露到公网。公网访问由反向代理和部署配置负责。

### 应收核销服务

部署单位是整个 `source/ar-fast/`，不能遗漏 `vendor`。在独立 Python 环境中安装组件及 `vendor/runtime-dependencies.lock` 所需依赖，配置数据库、私有数据目录、Hub 签名密钥、智云网络与凭据。具体入口见 [组件说明](source/ar-fast/README.md) 和 [部署说明](docs/deployment.md)。

仓库不包含业务工作簿、用户账号、模型密钥和智云凭据；仅克隆源码不会恢复现有平台的业务数据或授权。

## 验证与维护

- 根据改动运行相关测试，不以源码同步替代业务验收。
- 前端测试入口为 `npm run test:run -- <测试路径>`，正式构建使用上面的规范入口。
- Python 测试目录为 `source/tests`、`source/ar-fast/tests` 及对应 Skill 的测试目录；使用隔离的测试数据目录。
- 发布前检查活动财务任务、源码差异和回滚文件；发布后核对实际运行文件与公网静态资源。
- 财务写入仍需写前校验、工作副本和回读校验；不要用重复提交任务来验证部署。

本次同步执行源码清单、敏感文件排除与打包入口检查；没有触发真实核销任务，也不代表在新机器上完成了全部第三方集成验收。

## 数据与配置

Git 仅管理源码、测试和维护文档。用户资料、数据库、聊天记录、工作簿、授权文件、`.env`、私钥、日志、虚拟环境、依赖缓存和构建产物不在同步范围内。新环境应自行创建配置并从受控备份恢复业务数据。

## 来源与许可

后端基于 [QwenPaw](https://github.com/agentscope-ai/QwenPaw) 进行定制，保留包名与原有版权声明。上游 Apache-2.0 许可见 [source/LICENSE](source/LICENSE)。第三方 Skill、字体和内嵌依赖遵守各自目录中的许可；详见 [第三方说明](THIRD_PARTY_NOTICES.md)。
