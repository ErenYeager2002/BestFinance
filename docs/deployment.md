# 部署说明

## 服务组成

当前维护目标为 Ubuntu，部署根目录 `/home/lee/bestfinance`。源代码和运行数据分开，使用普通服务账号运行应用。

| 服务 | 入口 | 作用 |
| --- | --- | --- |
| Hub | `qwenpaw hub --host 127.0.0.1 --port 18000 --config <hub.yaml>` | 登录、权限、管理、聊天和前端 |
| AR API | `python -m uvicorn bestfinance_ar.app:create_app --factory --host 127.0.0.1 --port 18019` | 核销业务接口 |
| AR Worker | `python -m bestfinance_ar.worker --pools workflow --worker-id <唯一标识>` | 后台任务执行 |
| 反向代理 | 独立部署 | 对外入口与静态资源访问 |

Hub 对核销服务的代理目前固定为 `http://127.0.0.1:18019`，带短期签名身份。不要直接把 AR API 暴露给外部客户端。业务身份由 Hub 传入，前端不能自行指定用户。

## 核销配置

保留整个 `source/ar-fast` 目录，设置 `PYTHONPATH=<绝对路径>/source/ar-fast/src`。API 与 Worker 必须共享相同的数据库配置、私有材料目录和业务代码版本。

主要配置入口：

| 配置 | 用途 |
| --- | --- |
| `BESTFINANCE_AR_DATA_DIR` | 核销私有数据根目录 |
| `FINANCIAL_DATABASE_URL` | 数据库连接；生产显式指定 PostgreSQL，避免落到开发 SQLite 默认值 |
| `FINANCIAL_ENV` | 运行环境 |
| `FINANCIAL_ZHIYUN_BASE_URL` | 实际智云接口地址；代码中的部署默认值不能代替新环境配置 |
| `FINANCIAL_TRUSTED_ORIGINS` | 允许的网页来源 |
| `BESTFINANCE_AR_KEY_FILE` | AR 服务读取的签名密钥文件，内容须与 Hub 配套 |
| Hub 根目录下 `secrets/finance-engine.key` | Hub 与核销服务配套的签名密钥，不能提交 Git |

其余配置以 `source/ar-fast/src/bestfinance_ar` 和 `vendor/financial-core/backend/app/settings.py` 为准。网络出口、浏览器依赖、智云账号和模型授权由部署环境配置，仓库不携带。

数据库迁移是显式操作，应用启动不会自动升级数据库。仅在确认目标是新建空数据库后执行：

```bash
python -m bestfinance_ar.bootstrap --expected-revision none
```

已有数据库必须核实当前版本并传入对应 revision；不能对生产库照抄 `none`。

## 发布顺序

1. 核对代码差异、运行版本与活动任务；正在写入财务材料的任务结束后再切换。
2. 保留可用的当前服务配置和回滚版本；配置、数据与源码分别备份。
3. 安装本仓库后端源码，完整部署 AR 组件；不要用 PyPI 上游 `qwenpaw` 覆盖定制实现。
4. 以服务账号运行 `bin/build-console`。把 `dist` 发布到实际运行包的 `qwenpaw/console`；安装方式不同，目标绝对路径也不同。
5. 仅更新本次必要的服务，核对健康状态、API 行为与实际文件哈希；前端还需核对公网入口和引用资源。
6. 使用隔离测试材料验收。代码发布不自动授权重跑历史核销或修改生产工作簿。

本仓库提供现有源码与部署边界说明，不包含一键恢复生产环境的密钥、数据库或业务文件。
