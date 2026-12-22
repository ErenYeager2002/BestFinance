# 财务配置中心

入口：Hub 管理页面 → 财务配置中心。仅管理员维护，所有管理员共享一份配置。

## 系统连接

- 智云：账号、密码，可选地址。兼容核销、九点下单、应收抽查、销项和收款技能的环境变量和配置文件读取方式。
- 金蝶开放平台：Client ID、Client Secret、App Key、App Secret 及账套授权字段。
- 星辰网页登录：账号和密码。浏览器会话保存在各用户自己的运行目录，不互相复制。
- 金蝶月度账套：以公司为键的 accounts JSON 对象，兼容月度损益技能。

密码、密钥及配置文档保存在 Hub 既有加密凭据库的 finance-config 命名空间。接口不返回系统连接明文；编辑时空白表示保留原值。关闭启用后，空闲切换时移除平台管理的运行配置。运行环境已获授权的智能体能够使用其凭据，此功能不是同一运行环境内的逐工具秘密隔离。

配置保存和实际应用分开。保存后显示待应用；下次空闲请求或点击“应用到空闲环境”完成切换。任务执行中不停止、不重跑。已停止的运行环境在下次启动时应用。

普通用户是否获得连接以控制面分配的技能为准，不以用户自己编辑的本地技能清单作为授权。技能更新或重新安装不会删除共享配置。

## 业务规则与模板

管理员可按技能筛选、搜索、编辑已有规则或上传替换模板。

只允许覆盖技能现有 config/ 或 templates/ 下的支持类型，不允许添加脚本、凭据文件或越界路径。覆盖保存在技能包外，运行时应用到各自工作区；恢复默认使用当前技能版本的原始文件。新版技能移除原路径时，界面显示未匹配，不擅自把规则写到其他位置。

每次任务的盈亏表、到账流转表、发票、当期材料仍由业务任务提供。配置中心不代替外部系统授权、验证码处理、依赖安装或财务业务校验。

## 智能体读取入口

管理员可编辑并回看网址、账号等普通参数；密码、App Key、Secret 和含密钥的账套映射不回显，留空保留。新增 SMTP/IMAP SSL 参数，智云应用 ID 可配置。已有业务规则页保持不变，没有新增账套管理。配置投影 v3 在智能体工作区生成不含密钥的 FINANCE_CONFIG.md，并在 AGENTS.md 中维护独立标记段，提示先读取已有配置，缺失或认证失败时再询问。保留原 AGENTS.md 内容及邮件业务映射，停用时撤销对应运行配置。共享技能打包排除邮件真实凭据文件。

## 公开源码部署说明

智云地址和应用 ID 由部署方在管理中心填写，或通过服务端环境变量 `ZHIYUN_BASE` 和 `ZHIYUN_APP_ID` 提供。仓库不包含公司内网连接值。

## 受控制证任务

1. 从 [财务技能库](https://gitee.com/Lee157/finance-skills) 取同一提交的 `skills/bid-payment-kingdee-import`（1.4.2）及 `skills/sales-invoice-and-receipt-kingdee-import/scripts/kingdee_api.py`。在独立目录准备技能副本，核对空模板，把 `kingdee_api.py` 和本仓库的 `source/business-skills/bid-payment-kingdee-import/scripts/approved_job.py` 放入副本的 `scripts/`。
2. 按技能说明配置本地规则。在受信包内按需用 `profiles/<runtime_id>/<agent_id>/` 保存 `corporate-rules.json`、`personal-fixed-rules.json`。经人工确认的证据放在用户私有目录 `.finance/reviewed/<agent_id>/evidence.json`，对应摘要写在该配置目录的 `evidence.sha256`。密钥、个人配置和业务证据均留在部署环境。
3. 核对 Hub 的隔离运行依赖、用户权限和已授权智能体。首次切换前，确认原有生成台账和未入账文件已经迁入对应用户的 `.finance/generated.sqlite` 和 `.finance/outstanding/`，以免重复制证。
4. 在隔离环境验证完整包后，部署管理员在服务端调用 `FinanceStore(hub_root).register_checked(package_path, "1.4.2")` 登记版本，再调用 `activate(digest, actor_id, expected_active_digest=previous_digest)`。首次激活时 `previous_digest` 取 `None`，更新时按实际在用摘要核对。注册与激活分开，仓库更新不会自动改动在线版本。
5. 智能体通过 `run_finance_voucher` 提交任务。用测试材料核对独立校验、文件归属和异常记录，确认通过后再开放给使用人员。
