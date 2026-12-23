"""虚构数据验收测试：projects-intake templates and validation. No client data."""
import json, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import engagement as eg

def test_rmb():
    cases = {'1700': '壹仟柒佰元整', '5000': '伍仟元整', '14000': '壹万肆仟元整',
             '16900': '壹万陆仟玖佰元整', '60000': '陆万元整', '123456789.12': '壹亿贰仟叁佰肆拾伍万陆仟柒佰捌拾玖元壹角贰分'}
    for k, v in cases.items():
        assert eg.rmb_upper(k) == v, (k, eg.rmb_upper(k), v)

SPECS = {
 'financial-audit': {'fields': {'编号': 'TEST-001', '甲方': '示例甲公司', '基准日': '2026年12月31日', '审计年度': '2026', '编制基础': '企业会计准则', '资料提供截止日': '2027年1月31日', '费用小写': '12345.67', '报告份数': '叁份'}},
 'high-tech-special': {'fields': {'编号': 'TEST-002', '甲方': '示例乙公司', '研发费用年度列表': '2024年度、2025年度、2026年度', '高新收入年度': '2026年度', '资料提供截止日': '2027年1月31日', '出具报告截止日': '2027年3月31日', '费用小写': '9000', '研发专项费用': '4500', '高新收入专项费用': '4500'}},
 'capital-verification-change': {'fields': {'甲方': '示例丙公司', '验资截止日': '2026年6月30日', '审验起始日': '2026年1月1日', '审验截止日': '2026年6月30日', '增资或减资': '增资', '资料提供截止日': '2026年6月15日', '出具报告截止日': '2026年7月10日', '费用小写': '1700'}},
 'capital-verification-new': {'fields': {'甲方': '示例丁公司', '验资截止日': '2026年6月30日', '费用小写': '14000'}},
 'tax-cit': {'fields': {'编号': 'TEST-003', '甲方': '示例戊公司', '纳税年度': '2025', '费用小写': '5000'}},
 'tax-rd': {'fields': {'编号': 'TEST-003', '甲方': '示例戊公司', '纳税年度': '2025', '费用小写': '5000'}},
 'quotation': {'fields': {'致': '示例己公司', '服务对象及内容': '示例己公司2026年度财务报表进行审计', '项目名称': '2026年度财务报表审计', '报价小写': '20000', '联系人': '示例联系人', '日期': '2026年12月23日'}},
 'special-audit-reference': {'fields': {'编号': 'TEST-008', '甲方': '示例庚单位', '专项审计对象': '示例庚单位2026年度专项资金收支情况', '审核期间': '2026年1月至2026年12月', '费用小写': '8000'}},
}

def test_render_all():
    manifest = eg.load_manifest()
    assert {t['id'] for t in manifest['templates']} == set(SPECS)
    tmp = Path(tempfile.mkdtemp(prefix='engagement-test-'))
    try:
        for tid, spec in SPECS.items():
            out = tmp / tid
            r = eg.do_render_obj(tid, spec, out) if hasattr(eg, 'do_render_obj') else None
        # use CLI-style spec files
        for tid, spec in SPECS.items():
            sp = tmp / (tid + '.json')
            data = {'template': tid, **spec, '文件名': '待复核-' + tid + '.docx'}
            sp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            out = tmp / ('out-' + tid)
            r = eg.do_render(sp, out, pdf=False)
            assert r['ok'] and Path(r['items'][0]['file']).is_file()
            text = ''.join(n.text or '' for n in eg.E.fromstring(eg.ZipFile(r['items'][0]['file']).read('word/document.xml')).iter(eg.W + 't'))
            assert '{{' not in text and '【甲方】' not in text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_invalid():
    manifest = eg.load_manifest()
    t = eg.template_by_id('financial-audit', manifest)
    try:
        eg.validate_and_prepare(t, {'甲方': '示例甲公司', '基准日': '2026年12月31日', '审计年度': '2025', '编制基础': '企业会计准则'}, [])
        raise AssertionError('year mismatch should fail')
    except ValueError as e:
        assert '年份' in str(e)
    t = eg.template_by_id('high-tech-special', manifest)
    try:
        eg.validate_and_prepare(t, {'甲方': '示例乙公司', '研发费用年度列表': '2024年度、2025年度、2026年度', '高新收入年度': '2026年度', '费用小写': '9000', '研发专项费用': '4000', '高新收入专项费用': '4000'}, [])
        raise AssertionError('sum mismatch should fail')
    except ValueError as e:
        assert '合计' in str(e).replace('≠', '合计') or '费用' in str(e)
    t = eg.template_by_id('tax-cit', manifest)
    try:
        eg.validate_and_prepare(t, {'甲方': '示例公司', '纳税年度': '2025', '未知字段': 'x'}, [])
        raise AssertionError('unknown field should fail')
    except ValueError as e:
        assert '未知字段' in str(e)

if __name__ == '__main__':
    test_rmb(); test_render_all(); test_invalid()
    print('engagement tests passed')
