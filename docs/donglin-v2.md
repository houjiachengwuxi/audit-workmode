# 东林三版操作与验收

## 新项目从这里开始

工作目录 仓库根目录。正式取版仅从 clients/donglin/masters 读取。三本可各自维护，共用 common 辅表。D 盘两本与 E 盘 final 留作历史通用版，不直接替换在做项目。三套都是内部工作母版，必须经负责人确认适用制度、期间、会计政策、财务报表和附注。

|制度|本期/上期映射|资产负债表|利润表|现金流量表|
|---|---|---|---|---|
|CAS 企业会计准则|J / I|A2:F48|A2:D50|A1:C44|
|EAS 企业会计制度|K / J|O2:T48|O2:Q42|O1:Q44|
|SCAS 小企业会计准则|L / K|AD2:AI39|AA2:AD39|AA1:AD30|

三张表分别为 ZK3.1、ZK3.2、ZK3.3。Z9.1 与 Z9.2 的映射列不同。夹在报表区之间的辅助计算保留，其他制度区隐藏。报表列的历史标签和公式范围有差异，查看 clients/donglin/record/制度列映射.csv。财报附注 ZK4 为通用参考，不能直接打印作制度专属附注。权益变动表 ZK3.4、ZK3.5 按业务和制度复核，上期表头已按上年设置。年度版本不用于未经调整的短期报表。

## 作业步骤

1. 负责人记录选用依据和例外。计划岗确认风险和循环。文档岗确认辅助系统 A:H 列及期间、余额方向和末级口径。不得在真实项目中套用模拟数据。以下为新建的本地模拟命令。
2. 新建后核对 Z0 报告期间及客户、清理样例，WPS 禁止更新外链，重算并保存项目副本。工作副本内的委托方、签字、复核和意见按事实填写。Z1 初始状态为待复核。
3. 只派发项目范围内的工作表。实际 Worker 另加 --worktree 与 --spec-file，去掉 --print-only。单一编制人合并。检查报告必须写入新文件。
4. 每次合并后再次全量重算。先看公式检查，再看金额差额、缺失和判断项。检查返回 2 表示需复核。返回 0 也须对原始资料和业务判断负责。禁止通过清除错误值、把未知改为零或删除行来过检查。

~~~powershell
python -B toolkit/audit_ops.py donglin init projects-out/示范一 --company 虚构甲公司 --firm 模拟事务所 --policy CAS --start 2025-01-01 --end 2025-12-31
node toolkit/worker-route.mjs --print-only --audit-task 编制 --audit-policy CAS --audit-sheets 主/A6,主/D1
python -B toolkit/audit_ops.py donglin check 主/A6 主/D1 --project projects-out/示范一
python -B toolkit/audit_ops.py donglin balance projects-out/示范一 --out projects-out/示范一/4_项目承做/07_质量复核/复核01.json
~~~

按实际制度换代码。CAS 在一般非金融企业口径下，重点核金融工具、合同、租赁、权益变动和所得税。2026 年起注意解释 19、20 的具体衔接。EAS 核对适用资格、坏账与其他准备、预提待摊、利润分配及附表，不能拼接准则表式。SCAS 先核对主体资格，重点查成本、实际损失与误计提的减值准备。SCAS 的 A6 第12行不能因模板存在就计提。相关项目调整须有依据。带“先复核”的表须经负责人确认后单独处理，系统不自动放行。制度规则是风险提示和部分算术核验，尚未覆盖全部准则条款及行业例外。

## 断链处理与现金流

A7 原来指向 A6-2，B11 原来指向 B11-2，旧档同样断链。A7 B21:F25 与 B11 B19:F24 用作人工错报记录，B 列说明、C/D 列报表和明细、E/F 列借贷额。填调整索引，复核 Z6.1 第9至132行和原证据。无事项须写明依据。Q24 原为 TB3!F143，旧表为资产处置收益，当前利润表该行无对应标题，净利由22减23。清理为隔行，资产处置业务仍须追索 Z9.1 第125行及列报去向。不可据此认定业务不存在。

小企业现金流新增独立年度列示区。AC 取本年，AD 录经复核的上年明细，不能把空白当成零。AC25 取 ZK5.2 D191，AC24 用原合计 B35 减 AC25。核实合计中是否有非借款利息、其他融资费用、代付等。原表 B20、B21、B25、B26、B32、B36、B39 等不能直接套入新分类，要逐项解释或重分类。核对期初现金与现金等价物口径。报告检查原取数与新版经营、投资、筹资及期末现金差额。自动检查无法识别所有相互抵销的分类差错。

## 函证

按 skills/audit-letters/SKILL.md 及 [原手册](donglin.md) 的字段说明办。只在本地使用核实过的输入。原 Excel 宏无需执行。安装 LibreOffice 后可带 --pdf 批量生成预览。核对原始文件后建立未发送台账。各项须填来源、选择依据、独立核址、寄发及回函证据，未得到可靠回函时交负责人决定替代程序。

~~~powershell
python -B toolkit/audit_ops.py letters clients/donglin/虚构输入.json clients/donglin/新示例 --pdf
python -B toolkit/letter_log.py clients/donglin/虚构输入.json clients/donglin/新示例 clients/donglin/新示例/函证跟踪.json
~~~

## 独立版本维护

python -B toolkit/master_review.py 新差异.json 逐表检查 XML 同一性，不能推定会计处理相同。批量修复仅接受同名科目表、同位置、同标题和同原公式的普通数值格。计划 JSON 形如以下示例，仅演示等价变换。

~~~json
[{"sheet":"A6","cell":"G12","label":"应收账款","old":"ROUND(D12-E12+F12,2)","new":"ROUND(D12+F12-E12,2)"}]
~~~

python -B toolkit/master_review.py 新候选目录 --plan 修改.json 生成三份候选和哈希，任何不匹配均停止。只接受人工审阅过的计划。不得直接更改冻结版，先在副本验收再按制度分别归档旧版、升级文件和 version.json，保留旧项目使用的版本。比对共享公式时用 openpyxl 的公式翻译器展开坐标，不经它回写工作簿。缺少该依赖时保守列出更多差异。

## 依据与局限

- [财政部一般企业报表格式](https://kjs.mof.gov.cn/zhengcefabu/201905/t20190510_3254992.htm)、[企业会计制度适用答复](https://www.mof.gov.cn/bd/mhwzzxly/hjs/202401/t20240130_3927806.htm)。
- [企业会计准则解释第19号](https://kjs.mof.gov.cn/zhengcefabu/202512/t20251218_3979556.htm)、[第20号](https://kjs.mof.gov.cn/zhengcefabu/202606/t20260615_3991686.htm)。
- [小企业会计准则](https://kjs.mof.gov.cn/zhengcefabu/201111/t20111107_605525.htm)及[附录第78至79页](https://kjs.mof.gov.cn/zhengcefabu/201111/P020111118325852734144.pdf#page=78)。
- [中注协函证应用指南](https://cicpa.org.cn/xxfb/tzgg/202304/W020230410260829914284.pdf)。

上述核对限列明资料。三个质检文件夹按 Excel 表名及结构建立索引，未把历史项目内容导入母版。6 处遗留错误缓存位于账号管理 AC52 和索引_NK 的 D7、D10、D50、D51、D77。保留外链、历史失效定义名称和样例，禁止未经复核直接对外分发。


新项目按 [目录 v1.0](layout-v1.md) 建档，样例不注册。负责人复核身份后仅对正式新项目使用 audit.cmd layout register 项目根。
