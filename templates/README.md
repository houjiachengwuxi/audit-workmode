# 空白模板快速部署

取得任一私有仓库的读取权限后，克隆仓库并进入仓库根目录。安装 Python 和 lxml。Orca 岗位安装另见 [部署说明](../docs/onboarding.md)。

```powershell
python -m pip install lxml
python -B toolkit/audit_ops.py donglin init projects-out/模拟项目 --company 示例甲公司 --firm 示例事务所 --policy CAS --start 2025-01-01 --end 2025-12-31
python -B toolkit/audit_ops.py layout check projects-out/模拟项目
```

按实际制度选择 CAS（企业会计准则）、EAS（企业会计制度）或 SCAS（小企业会计准则）。主簿、辅助系统和工作台自动放入实质性底稿目录。在项目副本中禁用外链更新，重新计算并保存后再核对。旧版外链公式可能仍需人工复核。工作台刷新只需要 Python。

函证目录包含两个银行 Word 模板及一个无宏往来 Excel 模板。请填写实际回函地址、经办人及联系方式，复核事务所名称和函证内容后再交付。
