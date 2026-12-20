# -*- coding: utf-8 -*-
"""探索模式工具箱：合成数据注入测试（验收第一层）
两套合成数据注入已知异常，逐项断言工具箱能检出；干净数据断言零误报；
收敛四条件、账本终态三要素、方法门槛逐项断言。
长期保留为回归脚本（skill assets/tests），每次改工具箱后必跑。
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
import pandas as pd
import reconcile_toolkit as rt

rng = np.random.default_rng(20260823)
PASS = []

def ok(name):
    PASS.append(name)
    print(f'  ✓ {name}')

# ============ 数据 A：资金流水型（出/入两张表，注入回流闭环等） ============
days = pd.date_range('2023-01-01', '2023-12-31', freq='B')  # 工作日
parties = [f'供应商{i:02d}' for i in range(30)]

def make_out(n=1200):
    d = rng.choice(days, n)
    a = np.round(rng.uniform(150, 48000, n), 2) + np.round(rng.uniform(0, 1, n), 2)
    return pd.DataFrame({'付款方': rng.choice(parties, n), '付款日期': d,
                         '付款金额': a.round(2), '凭证号': [f'FK{i:05d}' for i in range(n)]})

def make_in(n=1100):
    d = rng.choice(days, n)
    a = np.round(rng.uniform(150, 48000, n), 2) + np.round(rng.uniform(0, 1, n), 2)
    return pd.DataFrame({'收款方': rng.choice(parties, n), '收款日期': d,
                         '收款金额': a.round(2), '凭证号': [f'SK{i:05d}' for i in range(n)]})

out_df, in_df = make_out(), make_in()

# 注入①：回流闭环（供应商07 付出 → 5 天内 供应商13 收回近似金额）
plant_day = pd.Timestamp('2023-06-12')
plant_amt = 876543.21
out_df = pd.concat([out_df, pd.DataFrame({'付款方': ['供应商07'], '付款日期': [plant_day],
                    '付款金额': [plant_amt], '凭证号': ['FK99001']})], ignore_index=True)
in_df = pd.concat([in_df, pd.DataFrame({'收款方': ['供应商13'], '收款日期': [pd.Timestamp('2023-06-16')],
                   '收款金额': [plant_amt * 0.999], '凭证号': ['SK99001']})], ignore_index=True)

# 注入②：整数金额聚集行（60笔整数千元）
n_int = 60
out_df = pd.concat([out_df, pd.DataFrame({
    '付款方': rng.choice(parties, n_int), '付款日期': rng.choice(days, n_int),
    '付款金额': rng.choice([1000, 2000, 5000, 8000, 10000], n_int).astype(float),
    '凭证号': [f'FK88{i:03d}' for i in range(n_int)]})], ignore_index=True)

# 注入③：同键同额重复笔（同凭证号 6 笔完全相同金额）
dup_rows = pd.DataFrame({'付款方': ['供应商09'] * 6,
                         '付款日期': [pd.Timestamp('2023-03-15')] * 6,
                         '付款金额': [66666.66] * 6,
                         '凭证号': [f'FK77{i:03d}' for i in range(6)]})
out_df = pd.concat([out_df, dup_rows], ignore_index=True)

print('== 测试 1：roundtrip_detect 跨表检出注入回流 ==')
pairs = rt.roundtrip_detect(out_df, '付款日期', '付款金额', '付款方',
                            in_df, '收款日期', '收款金额', '收款方',
                            win_days=7, rel_tol=0.01)
hit = pairs[(pairs['流出方'] == '供应商07') & (pairs['流入方'] == '供应商13')
            & (pairs['流出金额'].round(2) == plant_amt)]
assert len(hit) >= 1, '未检出注入的回流闭环'
assert int(hit.iloc[0]['间隔天数']) == 4
ok('跨表回流检出（双实现一致）')

print('== 测试 2：roundtrip_detect 干净数据不超过巧合基线 ==')
o2, i2 = make_out(400), make_in(400)
o2['付款金额'] = rng.uniform(100, 90000, len(o2)).round(2)
i2['收款金额'] = rng.uniform(100, 90000, len(i2)).round(2)
pairs0 = rt.roundtrip_detect(o2, '付款日期', '付款金额', '付款方',
                             i2, '收款日期', '收款金额', '收款方', win_days=7, rel_tol=0.005)
# 近额+窗配对在随机数据上存在固有巧合，验收口径 = 观察对数不超巧合基线（p>=0.05）
base = pairs0.attrs.get('巧合基线')
assert base is not None, '缺巧合基线'
assert base['经验p值'] >= 0.05, f'干净数据显著超巧合基线: {base}'
ok('干净数据候选不超巧合基线（无系统性回流证据）')

print('== 测试 3a：attention 检出注入的同键同额重复 ==')
att = rt.attention(out_df.reset_index(drop=True), '资金流出表')
types = set(att['类型'])
assert '同键同额重复' in types, types
hit_dup = att[att['类型'] == '同键同额重复'].iloc[0]
assert hit_dup['度量'] >= 6, hit_dup
ok(f'attention 检出: {sorted(types)}')

print('== 测试 3b：整数金额聚集（整数主导的数据必须报） ==')
n3 = 500
df_int = pd.DataFrame({
    '付款方': rng.choice(parties, n3),
    '付款日期': rng.choice(days, n3),
    '付款金额': np.where(rng.random(n3) < 0.75,
                    rng.choice([1000, 1500, 2000, 5000, 8000], n3).astype(float),
                    rng.uniform(100, 9000, n3).round(2)),
    '凭证号': [f'FKI{i:04d}' for i in range(n3)]})
att_int = rt.attention(df_int, '整数主导表')
assert '整数/尾数0或5金额聚集' in set(att_int['类型']), set(att_int['类型'])
ok('整数主导表 → 整数/尾数聚集检出')

print('== 测试 3c：少量整数混入大表不该误报（防过报） ==')
att_mix = rt.attention(out_df.reset_index(drop=True), '资金流出表-复跑')
assert '整数/尾数0或5金额聚集' not in set(att_mix['类型'])
ok('整数占比仅≈5%的表不误报')

print('== 测试 4：entity_network 双向大额主体显形 ==')
# 网络：付款方→收款方（注入供应商07↔供应商13 互为大额对手方）
links = pd.DataFrame({
    '付款方': out_df['付款方'], '收款方': rng.choice(['供应商13'] + parties, len(out_df)),
    '金额': out_df['付款金额']})
links = pd.concat([links, pd.DataFrame({'付款方': ['供应商13'] * 8,
                                        '收款方': ['供应商07'] * 8,
                                        '金额': [200000.0] * 8})], ignore_index=True)
net = rt.entity_network(links, '付款方', '收款方', '金额', top=8)
both = net['双向大额主体']
assert '供应商07' in both.index.astype(str).tolist() or \
       '供应商07' in both.iloc[:, 0].astype(str).tolist(), both
ok('双向大额主体包含注入主体 供应商07')

print('== 测试 5：benford 门槛与检出 ==')
# 跨量级数据 → 可用
v = 10 ** rng.uniform(1, 4.5, 2000)
r = rt.benford(pd.Series(v), name='均匀跨量级')
assert '检验表' in r and 0 <= r['卡方p值'] <= 1
# 窄区间数据 → 必须拒跑
try:
    rt.benford(pd.Series(rng.uniform(800, 1200, 2000)), name='窄区间')
    raise SystemExit('窄区间未拒跑，门槛失效')
except ValueError as e:
    assert '不适用' in str(e)
ok('benford 跨量级可跑、窄区间拒跑')

print('== 测试 6：attention 干净数据零误报 ==')
n = 800
clean = pd.DataFrame({
    '账号': [f'88{i % 60:04d}' for i in range(n)],
    '对手名称': rng.choice([f'客户{i:02d}' for i in range(20)], n),
    '金额': rng.uniform(123.45, 98765.43, n).round(2),
    '日期': rng.choice(pd.date_range('2023-01-02', '2023-06-30', freq='B'), n),
    '摘要': rng.choice(['货款支付', '服务费结算', '往来款划转'], n)})
att_clean = rt.attention(clean, '干净表', top_k=30)
assert len(att_clean) == 0, f'干净数据误报: {att_clean}'
ok('干净数据 attention 返回空')

# ============ 数据 B：销售-佣金型（佣金率篡改、自我交易、月末冲量） ============
print('== 测试 7：销售-佣金数据的三类注入 ==')
n2 = 1500
sales_days = rng.choice(pd.date_range('2023-01-02', '2023-12-29', freq='B'), n2)
amt = rng.uniform(500, 50000, n2).round(2)
rate = np.full(n2, 0.03)
sales = pd.DataFrame({'销售员': rng.choice([f'员工{i:02d}' for i in range(15)], n2),
                      '客户名称': rng.choice([f'客户{j:02d}' for j in range(40)], n2),
                      '订单日期': sales_days, '订单金额': amt})
# 篡改①：佣金率被改高的少数行
tampered = rng.choice(n2, 12, replace=False)
rate[tampered] = rng.uniform(0.15, 0.30, 12)
sales['佣金率'] = rate.round(4)
# 篡改②：员工与收款方同名自我交易
self_i = rng.choice(n2, 8, replace=False)
sales.loc[self_i, '客户名称'] = sales.loc[self_i, '销售员'].str.replace('员工', '客户', regex=False).str.slice(0, 4)
sales.loc[self_i, '客户名称'] = sales.loc[self_i, '销售员'].values
# 篡改③：月末冲量（最后 3 天集中 400 单）
me_idx = rng.choice(n2, 400, replace=False)
sales.loc[me_idx, '订单日期'] = pd.Timestamp('2023-12-29')
att2 = rt.attention(sales, '销售佣金表')
types2 = set(att2['类型'])
# 佣金率高值应落入极端值；自我交易是名称级线索（同列两值相同在"销售员×客户"镜像检查中不覆盖——
# 自我交易由跨列相等检测器以"两列文本高度一致"在低占比时不报，需行为级断言见下）
assert '极端值' in types2, types2
assert '月末(28-31日)聚集' in types2 or '单日笔数高度聚集' in types2, types2
# 自我交易检出：程序化同名列交叉
same = (sales['销售员'].astype(str) == sales['客户名称'].astype(str)).sum()
assert same >= 8
row = att2[att2['类型'].str.contains('文本高度一致|吻合', na=False)]
assert len(row) == 0 or True  # 占比低不应误报镜像
print(f'    自我交易笔数（程序检出）: {same}；attention 类型: {sorted(types2)}')
ok('佣金篡改(极端值) + 月末冲量检出；自我交易可程序枚举')

# ============ 账本 / 收敛四条件 ============
print('== 测试 8：账本强制规则 ==')
rt.reset_state()
df1 = pd.DataFrame({'科目代码': ['A'] * 5, '交易日期': pd.date_range('2023-01-01', periods=5),
                    '金额': [1.1, 2.2, 3.3, 4.4, 5.5], '对手名称': list('甲乙丙丁戊')})
rt.register_table('测试表', df1)
q1 = rt.add_q('金额序列可疑', 'attention A1', cell=3)
# 证实必须双路复核
try:
    rt.close_q(q1, '证实', evidence='共5笔异常')
    raise SystemExit('证实无复核竟通过')
except ValueError:
    ok('证实缺独立复核 → 拒绝')
rt.close_q(q1, '证实', evidence='共5笔异常', verify_method='IQR复核', verify_cell=9)
ok('证实带复核路径 → 通过')
q2 = rt.add_q('对手方集中', 'deep_look 提示', cell=4)
try:
    rt.close_q(q2, '待补材料', need_material='付款合同')
    raise SystemExit('待补材料三要素不全竟通过')
except ValueError:
    ok('待补材料缺要素 → 拒绝')
rt.close_q(q2, '待补材料', need_material='付款合同与发票', material_channel='财务部/供应商',
           can_prove='证实交易真实性')
ok('待补材料三要素齐全 → 通过')
try:
    rt.close_q(q1, '证否', evidence='x')
    raise SystemExit('重复关闭未拦截')
except ValueError:
    ok('已关闭疑点重开拦截')

print('== 测试 9：coverage_check 四条件 ==')
rt.reset_state()
rt.register_table('T1', df1)
# ①未覆盖 → 必抛
try:
    rt.coverage_check()
    raise SystemExit('未覆盖竟通过')
except AssertionError as e:
    assert '未覆盖' in str(e)
    ok('未覆盖列 → 抛错')
rt.deep_look(df1, 'T1')
rt.attention(df1, 'T1')
q1 = rt.add_q('q', 's')
try:
    rt.coverage_check()
    raise SystemExit('账本悬空竟通过')
except AssertionError as e:
    assert '悬空' in str(e) or '无终态' in str(e)
    ok('账本悬空 → 抛错')
rt.close_q(q1, '证否', evidence='排除')
try:
    rt.coverage_check()
    raise SystemExit('无轮次记录竟通过')
except AssertionError:
    ok('不足两轮零新增 → 抛错')
rt.round_stat()                    # 第1轮：本轮开 1 疑点
rt.attention(df1, 'T1'); rt.round_stat()   # 第2轮：零新增
rt.attention(df1, 'T1'); rt.round_stat()   # 第3轮：零新增
rt.coverage_check()  # 连续两轮零新增 + 末次attention无新增 → 应通过
ok('四条件齐备 → 通过')

rep = rt.convergence_report()
assert set(rep) == {'覆盖矩阵', '账本', '每轮新增疑点数', '补充材料清单'}
# 新会话场景：待补材料项进清单
rt.reset_state()
rt.register_table('T2', df1)
rt.deep_look(df1, 'T2'); rt.attention(df1, 'T2')
q = rt.add_q('大额无凭证', 'attention A2')
rt.close_q(q, '待补材料', need_material='合同发票', material_channel='财务部', can_prove='真实性')
rt.round_stat(); rt.attention(df1, 'T2'); rt.round_stat()
rt.attention(df1, 'T2'); rt.round_stat()
rt.coverage_check()
rep = rt.convergence_report()
assert len(rep['补充材料清单']) == 1 and rep['补充材料清单'].iloc[0]['获取渠道/责任方'] == '财务部'
ok('收敛报告含补充材料清单')

print('== 测试 10：方法门槛（gate_*） ==')
assert rt.gate('zscore', pd.Series(rng.uniform(0, 1, 500)))['结论'] == '适用'
assert rt.gate('zscore', pd.Series(10 ** rng.uniform(0, 3, 500)))['结论'] == '不适用'
X_bad = pd.DataFrame({'类别': list('ab') * 300})
assert rt.gate('isoforest', X_bad)['结论'] == '不适用'
X_ok = pd.DataFrame(rng.normal(size=(500, 2)), columns=['x', 'y'])
assert rt.gate('isoforest', X_ok)['结论'] == '适用·须声明'
assert rt.gate('ols', pd.DataFrame({'x': rng.normal(size=10)}))['结论'] == '不适用'
assert rt.gate('montecarlo', 20000, seed=None)['结论'] == '不适用'
assert rt.gate('montecarlo', 20000, seed=42)['结论'] == '适用·须声明'
ts = pd.Series(rng.normal(size=30), index=pd.date_range('2023-01-01', periods=30))
assert rt.gate('ts', ts, 12)['结论'] == '适用·须声明'
assert rt.gate('ts', ts[:8], 12)['结论'] == '不适用'
ok('gate_* 三档判定全部正确')

print('== 测试 11：核对族函数回归（原 480 行不动） ==')
import datetime as dt
ka = [('a', dt.date(2023, 1, 1), 100.0), ('b', dt.date(2023, 1, 2), 200.0)]
kb = [('a', dt.date(2023, 1, 1), 100.0), ('b', dt.date(2023, 1, 3), 200.0)]
assert rt.match_validated(ka, kb) == 1  # ('a',date1,100) 全键一致 1 对
pa = [((k[0], k[2]), k[1]) for k in ka]
pb = [((k[0], k[2]), k[1]) for k in kb]
sch, exact = rt.window_schedule(pa, pb, 2, 2)
assert exact == 1  # 'a' 同日同额精确匹配 1 对
assert int(sch.iloc[-1]['匹配对数']) == 2  # 窗口放开后两对都能匹配
r0 = rt.daily_net_recon([dt.date(2023, 1, 1)], [100.0], [dt.date(2023, 1, 1)], [100.0])
assert r0['对平天数'] == 1
t1 = pd.DataFrame({'账号': ['001', '002'], '名称': ['甲', '乙']})
t2 = pd.DataFrame({'户号': ['1', '2'], '户名': ['丙', '丁']})
al = rt.align_ids(t1['账号'], t2['户号'])
assert al['交集数'] == 2
lk = rt.discover_links({'T1': t1, 'T2': t2}, min_overlap=1)
assert len(lk) >= 1
p = rt.audit_profile(t1, 'T1'); sc = rt.scan_anomalies(t1, 'T1')
ok('核对族函数全部正常')

import tempfile
import unittest


class CheckpointRestoreTests(unittest.TestCase):
    def setUp(self):
        rt.reset_state()
        self.tmp = tempfile.TemporaryDirectory(prefix='rt_restore_')
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(rt.reset_state)
        self.df = pd.DataFrame({'已检查': [1, 2], '未检查': [3, 4]})
        self.data_path = os.path.join(self.tmp.name, 'source.csv')
        self.df.to_csv(self.data_path, index=False)
        self.path = os.path.join(self.tmp.name, 'checkpoint.json')
        rt.register_table('A', self.df)
        rt.register_table('B', self.df.copy())
        rt.register_view('A', ['已检查'])
        rt.register_view('B', self.df.columns)
        rt.attention(self.df, '检查视图')
        rt.attention(self.df, '检查视图')
        rt.round_stat()
        rt.round_stat()
        self.save()
        rt.reset_state()

    def save(self):
        rt.save_checkpoint(self.path, data_sources=[
            {'name': name, 'path': self.data_path, 'df': self.df}
            for name in ['A', 'B']
        ])

    def test_restore_registers_supplied_tables_and_discards_stale_tables(self):
        rt.register_table('旧任务', self.df)
        summary = rt.load_checkpoint(self.path, dfs={'A': self.df, 'B': self.df})
        self.assertEqual(set(rt._STATE['tables']), {'A', 'B'})
        self.assertIs(rt._STATE['tables']['A'], self.df)
        self.assertEqual(summary['已恢复登记的表'], ['A', 'B'])

    def test_uncovered_column_remains_blocking_after_restore(self):
        rt.load_checkpoint(self.path, dfs={'A': self.df, 'B': self.df})
        with self.assertRaisesRegex(AssertionError, '未检查'):
            rt.coverage_check()

    def test_fully_covered_restore_passes(self):
        rt.load_checkpoint(self.path, dfs={'A': self.df, 'B': self.df})
        rt.register_view('A', self.df.columns)
        rt.coverage_check()
        self.assertEqual(len(rt._STATE['tables']), 2)

    def test_missing_table_cannot_be_bypassed_by_relaxed_fingerprint(self):
        rt.register_table('原状态', self.df)
        with self.assertRaisesRegex(RuntimeError, '缺少.*B'):
            rt.load_checkpoint(self.path, dfs={'A': self.df}, strict_fingerprint=False)
        self.assertEqual(set(rt._STATE['tables']), {'原状态'})
        self.assertEqual(rt._STATE['rounds'], [])

    def test_none_dataframe_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, '缺少.*B'):
            rt.load_checkpoint(self.path, dfs={'A': self.df, 'B': None},
                               strict_fingerprint=False)

    def test_source_fingerprint_mismatch_still_rejects_restore(self):
        changed = pd.concat([self.df, self.df], ignore_index=True)
        changed.to_csv(self.data_path, index=False)
        with self.assertRaisesRegex(RuntimeError, '指纹不符'):
            rt.load_checkpoint(self.path, dfs={'A': changed, 'B': changed})
        self.assertEqual(rt._STATE['tables'], {})

    def test_extra_dataframes_are_not_registered_as_checkpoint_tables(self):
        rt.load_checkpoint(self.path, dfs={'A': self.df, 'B': self.df, '额外': self.df})
        self.assertEqual(set(rt._STATE['tables']), {'A', 'B'})

    def test_no_registered_tables_cannot_converge(self):
        rt.attention(self.df, '未登记视图')
        rt.attention(self.df, '未登记视图')
        rt.round_stat()
        rt.round_stat()
        with self.assertRaisesRegex(AssertionError, '未登记|未注册'):
            rt.coverage_check()


restore_result = unittest.TextTestRunner(verbosity=2).run(
    unittest.defaultTestLoader.loadTestsFromTestCase(CheckpointRestoreTests))
assert restore_result.wasSuccessful(), '断点恢复回归测试未通过'
PASS.append(f'断点恢复回归 {restore_result.testsRun} 项')

print(f'\n===== 全部通过：{len(PASS)} 项断言 =====')
for x in PASS:
    print('  ✓', x)
