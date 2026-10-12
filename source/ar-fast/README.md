# BestFinance 应收核销极速版

本组件完整携带固定的核销引擎及其工作流服务。BestFinance Hub 验证用户登录后，将短期服务器签名身份交给本机独立服务；旧平台登录、SSH 转发和网页网关不参与请求。

- `src/bestfinance_ar`：身份映射、原生操作入口、管理员配置、显式数据库安装与独立 Worker。
- `vendor/financial-core`：按实际线上运行版本固定的引擎、数据库迁移、配置、脚本与模板。业务算法保持原样；来源和哈希见 `vendor/source-manifest.json`。
- `vendor/runtime-dependencies.lock`：线上实际运行依赖，部署按此文件安装。
- 前端源码位于 `../console-finance`，Hub 接入位于 `../qwenpaw/hub/finance_gateway.py`。部署说明见仓库根目录 `docs/deployment.md`。

部署单位是整个目录及锁定依赖，不能只安装 Python 包后遗漏 vendor 资产。配置 `PYTHONPATH=<组件目录>/src` 后，可执行：

```sh
python -m bestfinance_ar.bootstrap --expected-revision none
python -m uvicorn bestfinance_ar.app:create_app --factory --host 127.0.0.1 --port 18019
python -m bestfinance_ar.worker --pools workflow --worker-id bestfinance-native
```

`none` 只用于空数据库；已有数据库必须填写核实过的当前迁移版本。服务启动不会自动改表。正式部署所需环境、私有数据路径和签名密钥由部署脚本配置；密钥不能提交或发到聊天中。

普通用户首次打开工作区默认未授权。管理员可为明确用户授权并配置其独立智云凭据；员工不能修改配置或读取密码。有未结束任务或调查时拒绝撤权，须先完成或按流程取消。管理员的业务材料同样只属于自己，管理权限仅在专用配置接口生效。

开发默认可使用独立 SQLite；当前 Ubuntu 正式部署使用独立 PostgreSQL。数据库、工作簿与任务历史不随本仓库同步。真实核销仍应按平台的材料校验、日期顺序和写后回读流程执行。
