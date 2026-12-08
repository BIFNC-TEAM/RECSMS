# 测试与验收

从项目根目录运行。自动测试使用临时数据库，不向默认业务数据库写测试数据。

```powershell
..\.venv\Scripts\python.exe -X utf8 -m unittest discover -s test -t . -v
node --check web/app.js
node --check web/studio.js
node --check web/management.js
node --check web/office.js
git diff --check
```

当前统一业务验收见 [整改记录](../docs/REMEDIATION_ACCEPTANCE.md)。2026-12-08 全量发现 45 项，43 项通过，2 项可选集成测试跳过。

`test_unified.py` 覆盖 Word/结构化统一检索、多级目录、权限继承、下载限制、元数据校验与责任人转移、附件版本、历史恢复、正式稿与私有修订分离、废止替代、完整备份恢复、暂存恢复、审计分页及全量导出、北京时间筛选和目录深度。

`test_studio.py` 覆盖七阶段流程、专家名单/版本冻结、意见闭环、条款协作锁、冲突、富文本、导入导出、历史快照和恢复。单元测试中的 PDF 转换是适配层模拟，真实服务验收另见整改记录及下载原件。

PostgreSQL/Redis 分别使用 `RSMS_TEST_DATABASE_URL`、`RSMS_TEST_REDIS_URL`，未提供时跳过。PostgreSQL 测试创建独立随机 schema，必须使用专门测试库。真实云对象存储仍需目标环境验收。

## 独立浏览器验收库

`test/seed_acceptance.py` 拒绝覆盖已有验收数据库，生成明确标识的管理员、起草、评审、只读账号和演示文件。启动时以 `STANDARD_DB` 指向生成的验收库，勿指向正式库。验收至少覆盖：

1. 四角色登录与菜单、可见文件和按钮权限。
2. 统一工作台、标准文件、详情各标签、管理中心和窄屏导航。
3. 起草保存，提出意见及闭环，专家任务办理、退回、通过与发布。
4. Word 两账号协作、修订留痕、最后退出回写、历史比较与实际 PDF 下载。
5. 附件替换、历史恢复、只读正式稿、备份与恢复验证。

当前浏览器验收使用真实页面操作，截图位于 `docs/verification/unified-*.jpg`。原有 `test_*_ui.cjs`、`test_live_*.cjs` 中仍有针对旧独立文档库、旧三阶段流程和旧导航的场景，属于历史辅助脚本，不作为当前统一平台的验收入口，也未计入本次通过数量。手机号登录/验证码的后端自动测试继续保留，真实验证码验收不解题、不发送短信。

`legacy/` 保存退役流程的历史夹具，不进入当前 Python 默认发现。
