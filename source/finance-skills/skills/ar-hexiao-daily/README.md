# 应收核销日清（ar-hexiao-daily）

Skill **1.2** · 对应极速版核心 **1.6.24-lab.6.local.35.sales.9.balance.38** · 同步日期 **2026-10-10**。

通过对话指定核销日期和工作簿，由 Agent 调用本目录脚本完成智云取数、SO/SOD 判断、写前校验、盈亏写入、到账流转登记和写后回读。金额及确定性业务判断由代码完成。平台页面、任务调度和用户材料存储不包含在独立 Skill 中。

## 当前业务口径

- 以本次有效智云来源和当前工作簿重新核验。已有回款保留并跳过，缺失且归属、金额及容量可证明时补写；旧任务台账仅作审计，不直接决定新任务是否已做。
- 逐 SO 金额优先；没有逐 SO 明细时按既定顺序分配，完整校验父 AR 与关联订单的金额及依赖关系。
- 盈亏只写工作副本的「明细」。先生成核销日清并通过写前校验，写后回读；未结清时计提留空，整 SO 结清后按人民币或外币计提规则处理。
- 盈亏缺单与未交付分开判断。流转能唯一匹配且订单信息有明确依据时，按现行脚本处理订单信息登记、有效来源金额扣减和盈亏完成状态，保留已有历史内容及幂等检查。
- 到账流转按原到账日期、到账金额和付款方匹配，唯一弱匹配按现行规则处理。新增月份行前清除筛选，在全表最后一条业务记录下方追加；保留公式、历史内容并回读验证。
- 多日任务从早到晚逐日判定和写入，最后生成批次核销日清。流转不能安全写入时明确记录原因，保留已验证的盈亏结果。智云只读。

操作步骤与参数见 [SKILL.md](SKILL.md)；详细规则见 [config/业务规则.md](config/业务规则.md)。外币计提见 [references/boc-fx-accrual.md](references/boc-fx-accrual.md)。

## 独立安装和运行

```bash
python -m pip install -r requirements.txt
# 使用浏览器登录时安装 Chromium
python -m playwright install chromium
```

Selenium 备用入口依赖见 `requirements-rpa.txt`。运行环境须能访问智云；认证使用本机凭据库、`ZHIYUN_USER` / `ZHIYUN_PASS` 或现行登录会话，凭据不进入命令行或仓库。Agent 从当前技能根目录调用 `scripts/` 命令，按 SKILL 创建独立工作副本。真实财务材料、运行产物和本机凭据不进入仓库。

核心业务脚本与上述极速版逐文件对齐；独立包只调整说明路径、依赖声明和测试适配。升级 Gitee 不代表 Hub 或同事本机的安装副本已更新。

## 验证

启用 Python UTF-8 模式，确保测试及其子进程使用同一编码。PowerShell：

```powershell
$env:PYTHONUTF8 = "1"
python -m pytest tests/ scripts/ -v
```

Linux/macOS：`PYTHONUTF8=1 python3 -m pytest tests/ scripts/ -v`。

`tests/` 保留当前四组接口回归，`scripts/test_*.py` 覆盖当前核心规则、真实写入合成副本及回读。旧 1.1 用例按原字节保留在 `tests/legacy_v1_1/`，明确废弃且不参与当前测试收集，原因和重现版本见该目录 README。

依赖真实财务金标的用例只在提供受控材料时运行，不能将缺材料跳过宣称为真实任务验收。`test_unbound_journal.py` 中的旧平台重绑定集成用例需要 `/app/backend/app/ar_material_rebinding.py`，独立 Skill 不含该平台后端，缺少时明确跳过；其余台账结构校验仍执行。
