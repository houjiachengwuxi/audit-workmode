# -*- coding: utf-8 -*-
"""test_guard_v2.py —— 2026-09-10 凭据/哈希链/checkpoint 改造的验收测试。

设计要点：**每个新检查都必须证明"不是恒真"**。做法是每条正例都配一条反例
（篡改/缺凭据/伪凭据/指纹不符），反例必须被抓出来。只测正例的测试等于没测。

不依赖 IPython 内核：guard_start 需要真内核，这里按它的哈希算法手工构造日志记录，
从而能在普通 python 进程里测 guard_chain_verify / guard_verify / check_numbers_nb。
"""
import datetime as dt
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
TK = os.path.join(os.path.dirname(HERE), 'reconcile_toolkit.py')
spec = importlib.util.spec_from_file_location('rt', TK)
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)

PASS, FAIL = [], []


def ck(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(f'  [{"PASS" if cond else "FAIL"}] {name}' + (f'  — {detail}' if detail else ''))


# ---------- 按 guard_start 的算法手工造一条日志记录 ----------
def mkrec(seq, src, prev, out=''):
    rec = {'seq': seq, 'ts': dt.datetime.now().isoformat(timespec='seconds'),
           'source': src, 'src_len': len(src), 'truncated': False, 'result_head': out,
           'src_hash': rt._guard_h(rt._guard_norm(src)),
           'ret_hash': rt._guard_h(out),
           'prev_hash': prev}
    rec['rec_hash'] = rt._guard_h(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    return rec


def write_journal(path, recs):
    with open(path, 'w', encoding='utf-8') as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def mkcell(src, outputs=None, cred=None, ctype='code'):
    c = {'cell_type': ctype, 'metadata': {}, 'source': src}
    if ctype == 'code':
        c['outputs'] = outputs or []
        c['execution_count'] = 1
        if cred:
            c['metadata']['guard'] = cred
    return c


def stream_out(text):
    return [{'output_type': 'stream', 'name': 'stdout', 'text': text}]


class NB:
    """最小 notebook 替身：guard_verify / check_numbers_nb 只用到 .cells。"""
    def __init__(self, cells):
        self.cells = [_Cell(c) for c in cells]


class _Cell(dict):
    """dict 子类，同时提供属性访问 —— 兼容 guard_verify 里的 c.cell_type 写法。"""
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)


# 生命周期测试只替换 shell 获取边界，保留真实事件注册、回调、文件与哈希链。
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from IPython.core.events import EventManager


class GuardLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='rt_guard_lifecycle_')
        self.addCleanup(self.tmp.cleanup)
        self.ip = SimpleNamespace()
        self.ip.events = EventManager(self.ip, ['post_run_cell'])
        self.guards = []
        getter = patch('IPython.get_ipython', return_value=self.ip)
        self.get_ipython = getter.start()
        self.addCleanup(getter.stop)
        self.addCleanup(self._cleanup_guards)
        rt.reset_state()

    def _cleanup_guards(self):
        # RED 时 _STATE 可能已丢失旧守护，仍须释放全部测试句柄。
        for guard in self.guards:
            events = guard['ip'].events
            if guard['callback'] in events.callbacks['post_run_cell']:
                events.unregister('post_run_cell', guard['callback'])
            guard['state']['fh'].close()
        rt._STATE['guard'] = None
        rt.reset_state()

    def _start(self, filename):
        path = os.path.join(self.tmp.name, filename)
        self.assertEqual(rt.guard_start(path), path)
        guard = rt._STATE['guard']
        self.guards.append(guard)
        return guard

    def _emit(self, source):
        self.ip.events.trigger('post_run_cell', SimpleNamespace(
            info=SimpleNamespace(raw_cell=source), result=42))

    def _records(self, filename):
        with open(os.path.join(self.tmp.name, filename), encoding='utf-8') as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def _assert_chain(self, records):
        prev = 'GENESIS'
        for record in records:
            self.assertEqual(record['prev_hash'], prev)
            self.assertEqual(record['src_hash'], rt._guard_h(rt._guard_norm(record['source'])))
            self.assertEqual(record['ret_hash'], rt._guard_h(record['result_head']))
            payload = dict(record)
            rec_hash = payload.pop('rec_hash')
            self.assertEqual(rec_hash, rt._guard_h(json.dumps(
                payload, ensure_ascii=False, sort_keys=True)))
            prev = rec_hash

    def test_reset_closes_guard_before_new_task(self):
        old = self._start('old.jsonl')
        self._emit('old_task = 1')
        before = self._records('old.jsonl')
        rt._STATE['ledger'].append({'synthetic': True})
        rt.reset_state()
        with self.subTest(resource='callback'):
            self.assertEqual(self.ip.events.callbacks['post_run_cell'], [])
        with self.subTest(resource='file'):
            self.assertTrue(old['state']['fh'].closed)
        self.assertIsNone(rt._STATE['guard'])
        self.assertEqual(rt._STATE['ledger'], [])
        self._emit('between_tasks = 2')
        new = self._start('new.jsonl')
        self._emit('new_task = 3')
        self.assertEqual(self.ip.events.callbacks['post_run_cell'], [new['callback']])
        self.assertEqual(self._records('old.jsonl'), before)
        records = self._records('new.jsonl')
        self.assertEqual([r['source'] for r in records], ['new_task = 3'])
        self._assert_chain(records)

    def test_repeated_start_same_log_keeps_one_callback_and_chain(self):
        old = self._start('same.jsonl')
        self._emit('first_segment = 1')
        new = self._start('same.jsonl')
        with self.subTest(resource='callback'):
            self.assertEqual(self.ip.events.callbacks['post_run_cell'], [new['callback']])
        with self.subTest(resource='file'):
            self.assertTrue(old['state']['fh'].closed)
        self._emit('second_segment = 2')
        records = self._records('same.jsonl')
        self.assertEqual([r['source'] for r in records],
                         ['first_segment = 1', 'second_segment = 2'])
        self.assertEqual([r['seq'] for r in records], [1, 1])
        self._assert_chain(records)

    def test_switch_log_does_not_write_to_old_log(self):
        old = self._start('old.jsonl')
        self._emit('old_task = 1')
        before = self._records('old.jsonl')
        new = self._start('new.jsonl')
        with self.subTest(resource='callback'):
            self.assertEqual(self.ip.events.callbacks['post_run_cell'], [new['callback']])
        with self.subTest(resource='file'):
            self.assertTrue(old['state']['fh'].closed)
        self._emit('new_task = 2')
        self.assertEqual(self._records('old.jsonl'), before)
        records = self._records('new.jsonl')
        self.assertEqual([r['source'] for r in records], ['new_task = 2'])
        self._assert_chain(records)

    def test_stop_without_guard_is_idempotent(self):
        self.assertIsNone(rt.guard_stop())
        old = self._start('stopped.jsonl')
        self._emit('before_stop = 1')
        before = self._records('stopped.jsonl')
        self.assertIsNone(rt.guard_stop())
        self.assertIsNone(rt.guard_stop())
        self.assertIsNone(rt._STATE['guard'])
        self.assertTrue(old['state']['fh'].closed)
        self.assertEqual(self.ip.events.callbacks['post_run_cell'], [])
        self._emit('after_stop = 2')
        self.assertEqual(self._records('stopped.jsonl'), before)

    def test_start_without_ipython_preserves_existing_guard(self):
        old = self._start('old.jsonl')
        self.get_ipython.return_value = None
        rejected = os.path.join(self.tmp.name, 'rejected.jsonl')
        with self.assertRaisesRegex(RuntimeError, 'IPython'):
            rt.guard_start(rejected)
        self.assertIs(rt._STATE['guard'], old)
        self.assertFalse(old['state']['fh'].closed)
        self.assertEqual(self.ip.events.callbacks['post_run_cell'], [old['callback']])
        self.assertFalse(os.path.exists(rejected))
        self._emit('still_guarded = 1')
        self.assertEqual([r['source'] for r in self._records('old.jsonl')],
                         ['still_guarded = 1'])

    def test_replacement_unregisters_from_original_shell(self):
        old = self._start('old.jsonl')
        replacement = SimpleNamespace()
        replacement.events = EventManager(replacement, ['post_run_cell'])
        self.get_ipython.return_value = replacement
        new = self._start('new.jsonl')
        self.assertEqual(self.ip.events.callbacks['post_run_cell'], [])
        self.assertTrue(old['state']['fh'].closed)
        self.assertEqual(replacement.events.callbacks['post_run_cell'], [new['callback']])
        rt.guard_stop()
        self.assertEqual(replacement.events.callbacks['post_run_cell'], [])
        self.assertTrue(new['state']['fh'].closed)


class SummaryEvidenceTests(unittest.TestCase):
    def setUp(self):
        import nbformat
        self.nbf = nbformat
        self.tmp = tempfile.TemporaryDirectory(prefix='rt_summary_')
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'guard.jsonl')
        self.src = 'print(2468.75)'
        self.record = mkrec(1, self.src, 'GENESIS', '2468.75')
        write_journal(self.path, [self.record])
        self.code = nbformat.v4.new_code_cell(self.src, execution_count=1,
            outputs=[nbformat.v4.new_output('stream', name='stdout', text='2468.75\n')],
            metadata={'guard': rt.guard_credential(self.src, self.path)})
        self.summary = nbformat.v4.new_markdown_cell('总额为 2468.75。',
            metadata={'rt_summary_sources': [self.code.id]})

    def report(self, cells=None):
        nb = self.nbf.v4.new_notebook(cells=cells or [self.summary, self.code])
        return rt.check_numbers_nb(nb, journal_path=self.path)

    def test_front_summary_accepts_explicit_executed_source(self):
        self.assertTrue(self.report().empty)

    def test_ordinary_markdown_still_cannot_borrow_later_output(self):
        self.summary.metadata.clear()
        self.assertFalse(self.report().empty)

    def test_summary_rejects_unreferenced_number(self):
        self.summary.source += ' 另一笔 9876.54。'
        other = self.nbf.v4.new_code_cell('print(9876.54)', execution_count=2,
            outputs=[self.nbf.v4.new_output('stream', name='stdout', text='9876.54')])
        rep = self.report([self.summary, self.code, other])
        self.assertEqual(rep['数字'].tolist(), ['9876.54'])

    def test_summary_requires_source_in_notebook(self):
        self.summary.metadata['rt_summary_sources'] = ['missing-cell']
        self.assertFalse(self.report().empty)

    def test_summary_rejects_missing_or_borrowed_credentials(self):
        with self.subTest(case='missing'):
            self.code.metadata.clear()
            self.assertFalse(self.report().empty)
        with self.subTest(case='borrowed'):
            self.code.metadata['guard'] = rt.guard_credential(self.src, self.path)
            self.code.source = 'print(1111.11)'
            self.assertFalse(self.report().empty)

    def test_summary_rejects_wrong_record_or_broken_chain(self):
        with self.subTest(case='record'):
            self.code.metadata['guard']['rec_hash'] = 'not-the-record'
            self.assertFalse(self.report().empty)
        with self.subTest(case='chain'):
            self.code.metadata['guard'] = rt.guard_credential(self.src, self.path)
            self.record['result_head'] = 'tampered'
            write_journal(self.path, [self.record])
            self.assertFalse(self.report().empty)


class CaptureCellTests(unittest.TestCase):
    def setUp(self):
        from IPython.core.interactiveshell import InteractiveShell
        from traitlets.config import Config
        self.assertTrue(callable(getattr(rt, 'capture_cell', None)), '缺少受守护的 capture_cell')
        rt.reset_state()
        self.tmp = tempfile.TemporaryDirectory(prefix='rt_capture_')
        self.addCleanup(self.tmp.cleanup)
        InteractiveShell.clear_instance()
        self.addCleanup(InteractiveShell.clear_instance)
        self.ip = InteractiveShell.instance(config=Config({'HistoryManager': {'hist_file': ':memory:'}}))
        self.addCleanup(self.ip.history_manager.end_session)
        getter = patch('IPython.get_ipython', return_value=self.ip)
        getter.start()
        self.addCleanup(getter.stop)
        core_getter = patch('IPython.core.getipython.get_ipython', return_value=self.ip)
        core_getter.start()
        self.addCleanup(core_getter.stop)
        self.addCleanup(rt.reset_state)
        self.path = os.path.join(self.tmp.name, 'guard.jsonl')
        rt.guard_start(self.path)

    def test_capture_records_inner_source_and_original_output(self):
        source = "captured_value = 2468.75\nprint(captured_value)"
        cell = rt.capture_cell(source)
        self.assertEqual(self.ip.user_ns['captured_value'], 2468.75)
        self.assertEqual(cell.source, source)
        self.assertIn('2468.75', rt._cell_output_text(cell))
        self.assertEqual(cell.metadata['guard'], rt.guard_credential(source))
        self.assertIsNotNone(cell.execution_count)
        self.assertTrue(rt.guard_verify(NB([cell]), self.path).empty)
        self.assertTrue(rt.guard_chain_verify(self.path)[0])

    def test_outer_wrapper_is_not_mistaken_for_missing_business_code(self):
        self.ip.user_ns.update(rt=rt, inner="print(r'C:\\data\\file.csv')")
        result = self.ip.run_cell('captured = rt.capture_cell(inner)', store_history=True)
        self.assertTrue(result.success)
        cell = self.ip.user_ns['captured']
        self.assertIn('C:\\data\\file.csv', rt._cell_output_text(cell))
        self.assertTrue(rt.guard_verify(NB([cell]), self.path).empty)

    def test_capture_keeps_stderr_rich_output_and_expression_result(self):
        cell = rt.capture_cell("import sys\nfrom IPython.display import display, Markdown\nprint('warning-text', file=sys.stderr)\ndisplay(Markdown('**2468.75**'))\n2468.75")
        self.assertIn('warning-text', rt._cell_output_text(cell))
        self.assertTrue(any('text/markdown' in out.get('data', {}) for out in cell.outputs))
        self.assertIn('2468.75', rt._cell_output_text(cell))

    def test_failure_is_saved_with_traceback_and_credential(self):
        cell = rt.capture_cell("print('before-failure')\nraise ValueError('synthetic-error')")
        self.assertIn('before-failure', rt._cell_output_text(cell))
        errors = [out for out in cell.outputs if out.output_type == 'error']
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].ename, 'ValueError')
        self.assertIn('synthetic-error', '\n'.join(errors[0].traceback))
        self.assertIsNotNone(cell.metadata.get('guard'))

    def test_capture_without_guard_does_not_execute(self):
        rt.guard_stop()
        with self.assertRaisesRegex(RuntimeError, 'guard|守护'):
            rt.capture_cell('must_not_execute = 1')
        self.assertNotIn('must_not_execute', self.ip.user_ns)

    def test_unexecuted_literal_cannot_receive_inner_credential(self):
        source = 'print(8765.43)'
        rt.capture_cell('unused_source = ' + repr(source))
        self.assertIsNone(rt.guard_credential(source))


class AtomicSaveTests(unittest.TestCase):
    def setUp(self):
        import nbformat
        self.nbf = nbformat
        rt.reset_state()
        self.addCleanup(rt.reset_state)
        self.tmp = tempfile.TemporaryDirectory(prefix='rt_atomic_')
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'saved.json')
        self.old = b'{"previous": "complete"}\n'
        with open(self.path, 'wb') as f:
            f.write(self.old)
        self.nb = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell(
            'print(2468.75)', execution_count=1,
            metadata={'guard': {'src_hash': 'kept', 'rec_hash': 'kept-too'}},
            outputs=[nbformat.v4.new_output('stream', name='stdout', text='2468.75\n')])])

    def assert_previous_intact(self):
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), self.old)
        self.assertEqual(os.listdir(self.tmp.name), ['saved.json'])

    def notebook_writer(self):
        writer = getattr(rt, 'save_notebook', None)
        self.assertTrue(callable(writer), '缺少原子 notebook 保存入口')
        return writer

    def test_checkpoint_partial_write_preserves_previous_file(self):
        def fail(value, stream, **kwargs):
            stream.write('{"partial":')
            raise OSError('synthetic-write-failure')
        with patch('json.dump', side_effect=fail):
            with self.assertRaisesRegex(OSError, 'synthetic'):
                rt.save_checkpoint(self.path)
        self.assert_previous_intact()

    def test_failed_new_checkpoint_leaves_no_partial_file(self):
        os.remove(self.path)
        def fail(value, stream, **kwargs):
            stream.write('{')
            raise OSError('synthetic-write-failure')
        with patch('json.dump', side_effect=fail):
            with self.assertRaises(OSError):
                rt.save_checkpoint(self.path)
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_notebook_partial_write_preserves_previous_file(self):
        writer = self.notebook_writer()
        def fail(value, stream, **kwargs):
            stream.write('{"cells":[')
            raise OSError('synthetic-write-failure')
        with patch('nbformat.write', side_effect=fail):
            with self.assertRaisesRegex(OSError, 'synthetic'):
                writer(self.nb, self.path)
        self.assert_previous_intact()

    def test_replace_failure_preserves_checkpoint_and_notebook(self):
        writer = self.notebook_writer()
        for kind, save in [('checkpoint', lambda: rt.save_checkpoint(self.path)),
                           ('notebook', lambda: writer(self.nb, self.path))]:
            with self.subTest(kind=kind):
                with patch('os.replace', side_effect=PermissionError('synthetic-replace-failure')):
                    with self.assertRaises(PermissionError):
                        save()
                self.assert_previous_intact()

    def test_fsync_failure_preserves_checkpoint_and_notebook(self):
        writer = self.notebook_writer()
        for kind, save in [('checkpoint', lambda: rt.save_checkpoint(self.path)),
                           ('notebook', lambda: writer(self.nb, self.path))]:
            with self.subTest(kind=kind):
                with patch('os.fsync', side_effect=OSError('synthetic-fsync-failure')):
                    with self.assertRaises(OSError):
                        save()
                self.assert_previous_intact()

    def test_success_roundtrips_outputs_credentials_and_checkpoint(self):
        writer = self.notebook_writer()
        writer(self.nb, self.path)
        loaded = self.nbf.read(self.path, as_version=4)
        self.assertEqual(loaded, self.nb)
        rt.register_table('T', pd.DataFrame({'value': [1, 2]}))
        saved = rt.save_checkpoint(self.path, next_plan='继续复核')
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), saved)
        self.assertEqual(os.listdir(self.tmp.name), ['saved.json'])


if __name__ == '__main__':
    lifecycle_result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(GuardLifecycleTests))
    if '--guard-lifecycle-only' in sys.argv:
        sys.exit(0 if lifecycle_result.wasSuccessful() else 1)
    ck('guard 生命周期回归', lifecycle_result.wasSuccessful())
    fixes_result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(SummaryEvidenceTests))
    capture_result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CaptureCellTests))
    atomic_result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(AtomicSaveTests))
    ck('notebook 修复回归', fixes_result.wasSuccessful())
    ck('包装执行回归', capture_result.wasSuccessful())
    ck('原子保存回归', atomic_result.wasSuccessful())
    if '--notebook-fixes-only' in sys.argv:
        ok = (lifecycle_result.wasSuccessful() and fixes_result.wasSuccessful()
              and capture_result.wasSuccessful() and atomic_result.wasSuccessful())
        sys.exit(0 if ok else 1)


print('\n===== T1  _tokens_strict：消掉两类已知假阳性 =====')
cases = [
    ('## 4.2 结果',            [],            '章节编号（标题行）应被跳过'),
    ('# 一、环境',             [],            '一级标题同样跳过'),
    ('内核 d91dd711 活着',     [],            '十六进制 id 碎片 91/711 应被弃'),
    ('用 rt2 复核 L1 与 E7',   [],            '标识符后缀数字应被弃'),
    ('匹配率 62.97%',          ['62.97'],     '百分数保留'),
    ('降 0.86pp',              ['0.86'],      '单位后缀 pp 保留'),
    ('金额 1,234,567.89 元',   ['1234567.89'], '千分位保留并去逗号'),
    ('±30 天窗口',             ['30'],        '± 前缀保留'),
    ('残差 685行 / 1.78亿',    ['685', '1.78'], '中文单位保留'),
    ('正文里提到 4.2 节',      ['4.2'],       '非标题行的 4.2 仍算数字（不误杀）'),
]
for text, want, why in cases:
    got = rt._tokens_strict(text)
    ck(f'{why}: {text!r}', got == want, f'got={got} want={want}')

print('\n===== T2  checkpoint 往返 + 指纹拒绝接续 =====')
tmp = tempfile.mkdtemp(prefix='rt_ck_')
try:
    dataf = os.path.join(tmp, 'src.csv')
    df0 = pd.DataFrame({'账号': ['a', 'b', 'c'], '金额': [1.0, -2.0, 3.0]})
    df0.to_csv(dataf, index=False, encoding='utf-8-sig')

    rt.reset_state()
    rt.register_table('A表', df0)
    rt.register_view('A表', ['账号', '金额'])
    q = rt.add_q('某账户流出集中', 'attention: 账户维度 top1 占 100%')
    rt.close_q(q, '待补材料', need_material='代收代付协议', material_channel='集团资金部',
               can_prove='是否属常规安排')
    rt.round_stat()
    ckpt_path = os.path.join(tmp, 'checkpoint.json')
    ckd = rt.save_checkpoint(ckpt_path, mode='核对',
                             data_sources=[{'name': 'A表', 'path': dataf, 'df': df0,
                                           '口径': '裁共同区间+可对齐账户'}],
                             notebook_path=os.path.join(tmp, 'nb.ipynb'),
                             next_plan='下钻 C1 组', extra={'匹配率': 62.97})
    ck('checkpoint 落盘存在', os.path.exists(ckpt_path))
    ck('指纹含 rows/cols/cols_hash',
       {'rows', 'cols', 'cols_hash'} <= set(ckd['data_sources'][0]['fingerprint']))
    ck('schema 正确', ckd['schema'] == 'rt-checkpoint/1', ckd['schema'])
    ck('extra 入档', ckd['extra'] == {'匹配率': 62.97}, str(ckd['extra']))

    before = json.load(open(ckpt_path, encoding='utf-8'))
    rt.reset_state()
    ck('reset 后账本已清空', rt._STATE['ledger'] == [])
    summ = rt.load_checkpoint(ckpt_path, dfs={'A表': df0})
    ck('账本恢复 1 条', len(rt._STATE['ledger']) == 1, str(len(rt._STATE['ledger'])))
    ck('疑点终态恢复', rt._STATE['ledger'][0]['终态'] == '待补材料',
       rt._STATE['ledger'][0]['终态'])
    ck('qseq 恢复', rt._STATE['qseq'] == 1)
    ck('覆盖矩阵恢复（set 类型）',
       isinstance(rt._STATE['seen']['A表'], set) and rt._STATE['seen']['A表'] == {'账号', '金额'})
    ck('轮次恢复', len(rt._STATE['rounds']) == 1)
    ck('指纹无异常', summ['指纹异常'] == '无 ✓', str(summ['指纹异常']))
    ck('下一段计划恢复', summ['下一段计划'] == '下钻 C1 组', summ['下一段计划'])

    # 反例①：数据被换掉（行数变了）→ 必须拒绝接续
    df1 = pd.DataFrame({'账号': ['a', 'b', 'c', 'd'], '金额': [1.0, -2.0, 3.0, 4.0]})
    df1.to_csv(dataf, index=False, encoding='utf-8-sig')
    try:
        rt.load_checkpoint(ckpt_path, dfs={'A表': df1})
        ck('反例①数据被换 → 拒绝接续', False, '竟然放行了！')
    except RuntimeError as e:
        ck('反例①数据被换 → 拒绝接续', '拒绝接续' in str(e), str(e)[:70])
    # 反例②：同一份数据但显式放行 → 不抛，且如实报出异常
    s2 = rt.load_checkpoint(ckpt_path, dfs={'A表': df1}, strict_fingerprint=False)
    ck('反例②放行时仍如实报指纹异常', s2['指纹异常'] != '无 ✓' and s2['指纹异常'],
       str(s2['指纹异常'])[:70])
    # 反例③：文件不存在
    os.remove(dataf)
    try:
        rt.load_checkpoint(ckpt_path)
        ck('反例③源文件丢失 → 拒绝接续', False, '竟然放行了！')
    except RuntimeError as e:
        ck('反例③源文件丢失 → 拒绝接续', '文件不存在' in str(e), str(e)[:60])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('\n===== T3  哈希链：正例 + 三种篡改 =====')
tmp = tempfile.mkdtemp(prefix='rt_chain_')
try:
    jp = os.path.join(tmp, 'j.jsonl')
    srcs = ['df = pd.read_excel(P)', 'rt.window_match(A, B, 3)', 'rt.guard_verify(nb)']
    recs, prev = [], 'GENESIS'
    for i, s in enumerate(srcs, 1):
        r = mkrec(i, s, prev)
        recs.append(r)
        prev = r['rec_hash']
    write_journal(jp, recs)
    rt._STATE['guard'] = None
    ok, bad, stat = rt.guard_chain_verify(jp)
    ck('正例：完整链通过', ok and not bad, f'stat={stat}')
    ck('正例：可验证 3 条 / 旧格式 0 条',
       stat['可验证'] == 3 and stat['旧格式不可验证'] == 0, str(stat))
    head = stat['链头']

    # 反例①：改记录内容（不改 rec_hash）
    t1 = [dict(r) for r in recs]
    t1[1]['source'] = 'rt.window_match(A, B, 30)   # 偷偷把窗口改大'
    write_journal(jp, t1)
    ok, bad, _ = rt.guard_chain_verify(jp)
    ck('反例①篡改记录内容 → rec_hash 不匹配', not ok and any('rec_hash' in x for x in bad),
       str(bad)[:80])

    # 反例②：整条删除（抽换）
    write_journal(jp, [recs[0], recs[2]])
    ok, bad, _ = rt.guard_chain_verify(jp)
    ck('反例②删除中间记录 → prev_hash 断链', not ok and any('prev_hash' in x for x in bad),
       str(bad)[:80])

    # 反例③：截断尾部（把不利证据砍掉）
    write_journal(jp, recs[:2])
    ok, bad, st2 = rt.guard_chain_verify(jp)
    ck('反例③截断尾部 → 链头变化可被察觉', ok and st2['链头'] != head,
       f'原链头 {head[:12]}… 截断后 {st2["链头"][:12]}…')

    # 旧格式（无 rec_hash）→ 不算"断裂"，但**完整性未被证明** → 必须 ok=False。
    # 2026-09-10 修的空转假绿灯：旧契约在这里报 ok=True，等于把"什么都没验"当成"验过了"。
    # 历史任务第 1+2 段的 119 条记录正是全旧格式，当时报了「完整 ✓」。
    legacy = [{'seq': i, 'ts': 'x', 'source': s, 'src_len': len(s),
               'truncated': False, 'result_head': ''} for i, s in enumerate(srcs, 1)]
    write_journal(jp, legacy)
    ok, bad, st3 = rt.guard_chain_verify(jp)
    ck('旧格式日志 → 不报"断裂"但判 ok=False（完整性未被证明）',
       (not ok) and st3['空转'] is True and st3['旧格式不可验证'] == 3 and st3['可验证'] == 0,
       str(st3))
    ck('旧格式日志 → 唯一异常是"未被证明"告知，不假指控篡改/断链',
       len(bad) == 1 and '未被证明' in bad[0]
       and not any(k in bad[0] for k in ('prev_hash', 'rec_hash 不匹配', 'JSON 解析失败')),
       str(bad)[:160])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('\n===== T4  guard_verify 凭据检查：正例 + 缺凭据 + 伪凭据 =====')
tmp = tempfile.mkdtemp(prefix='rt_cred_')
try:
    jp = os.path.join(tmp, 'j.jsonl')
    s1, s2 = 'print(rt.window_match(A,B,3))', 'print(rt.daily_net_recon(A,B))'
    r1 = mkrec(1, s1, 'GENESIS')
    r2 = mkrec(2, s2, r1['rec_hash'])
    write_journal(jp, [r1, r2])
    rt._STATE['guard'] = None

    good1 = {'seq': 1, 'src_hash': r1['src_hash'], 'kernel_id': 'k1'}
    good2 = {'seq': 2, 'src_hash': r2['src_hash'], 'kernel_id': 'k1'}
    fake = {'seq': 9, 'src_hash': 'deadbeefdeadbeef', 'kernel_id': 'k1'}

    # 正例：两格都带合格凭据
    nb = NB([mkcell(s1, stream_out('62.97'), good1),
             mkcell('**结果解读**: 匹配率 62.97%', ctype='markdown'),
             mkcell(s2, stream_out('ok'), good2)])
    rep = rt.guard_verify(nb, journal_path=jp)
    hard = rep[rep['说明'].str.contains('缺内核凭据|凭据无效|哈希链|无法进行')] if len(rep) else rep
    ck('正例：无凭据类硬问题', len(hard) == 0, str(rep.to_dict('records'))[:160])

    # 反例①：缺凭据
    nb = NB([mkcell(s1, stream_out('62.97'), None),
             mkcell(s2, stream_out('ok'), good2)])
    rep = rt.guard_verify(nb, journal_path=jp)
    hits = rep[rep['说明'].str.contains('缺内核凭据')] if len(rep) else rep
    ck('反例①缺凭据 → 报硬问题', len(hits) == 1 and 'cell[0]' in hits.iloc[0]['项'],
       str(rep.to_dict('records'))[:160])

    # 反例②：伪凭据（hash 在日志里查无）
    nb = NB([mkcell(s1, stream_out('62.97'), fake),
             mkcell(s2, stream_out('ok'), good2)])
    rep = rt.guard_verify(nb, journal_path=jp)
    hits = rep[rep['说明'].str.contains('凭据无效')] if len(rep) else rep
    ck('反例②伪凭据 → 报"疑为伪造"', len(hits) == 1, str(rep.to_dict('records'))[:160])

    # 反例③：旧格式日志 → 报"无法进行"，且算硬问题（不静默通过）
    write_journal(jp, [{'seq': 1, 'ts': 'x', 'source': s1, 'src_len': len(s1),
                        'truncated': False, 'result_head': ''}])
    nb = NB([mkcell(s1, stream_out('62.97'), None)])
    rep = rt.guard_verify(nb, journal_path=jp)
    hits = rep[rep['说明'].str.contains('无法进行')] if len(rep) else rep
    ck('反例③旧格式日志 → 如实报"无法进行"而非通过', len(hits) == 1,
       str(rep.to_dict('records'))[:160])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('\n===== T5  check_numbers_nb：顺序 + 凭据双约束 =====')
tmp = tempfile.mkdtemp(prefix='rt_num_')
try:
    jp = os.path.join(tmp, 'j.jsonl')
    s1 = 'print(match_rate)'
    r1 = mkrec(1, s1, 'GENESIS')
    write_journal(jp, [r1])
    rt._STATE['guard'] = None
    cred = {'seq': 1, 'src_hash': r1['src_hash'], 'kernel_id': 'k1'}

    # 正例：数字来自**之前**一个带凭据的 code cell
    nb = NB([mkcell(s1, stream_out('匹配率 62.97%  残差 685 行'), cred),
             mkcell('**结果解读**: 匹配率 62.97%，残差 685 行。', ctype='markdown')])
    rep = rt.check_numbers_nb(nb, journal_path=jp)
    ck('正例：全部有据 → 空报告', len(rep) == 0, str(rep.to_dict('records'))[:120])

    # 反例①：同一格但**无凭据** → 源缺凭据
    nb = NB([mkcell(s1, stream_out('匹配率 62.97%'), None),
             mkcell('**结果解读**: 匹配率 62.97%。', ctype='markdown')])
    rep = rt.check_numbers_nb(nb, journal_path=jp)
    ck('反例①源格无凭据 → 判"源缺凭据"',
       len(rep) == 1 and rep.iloc[0]['判定'] == '源缺凭据' and rep.iloc[0]['数字'] == '62.97',
       str(rep.to_dict('records'))[:120])

    # 反例②：数字只在 markdown 里出现（bash 算完直接写）→ 无源
    nb = NB([mkcell(s1, stream_out('done'), cred),
             mkcell('**结果解读**: 未解释金额 5,725,069,172.37 元。', ctype='markdown')])
    rep = rt.check_numbers_nb(nb, journal_path=jp)
    ck('反例②绕过路径（只写 markdown）→ 判"无源"',
       len(rep) == 1 and rep.iloc[0]['判定'] == '无源',
       str(rep.to_dict('records'))[:120])

    # 反例③：顺序颠倒 —— 数字出现在**后面**的 code cell，不能给前面的结论背书
    nb = NB([mkcell('**结果解读**: 匹配率 95.91%。', ctype='markdown'),
             mkcell(s1, stream_out('匹配率 95.91%'), cred)])
    rep = rt.check_numbers_nb(nb, journal_path=jp)
    ck('反例③先结论后数据 → 判"无源"（顺序约束生效）',
       len(rep) == 1 and rep.iloc[0]['首现格'] == 0, str(rep.to_dict('records'))[:120])

    # 反例④：require_credential=False 时反例①应放行（旧 notebook 兼容口径）
    nb = NB([mkcell(s1, stream_out('匹配率 62.97%'), None),
             mkcell('**结果解读**: 匹配率 62.97%。', ctype='markdown')])
    rep = rt.check_numbers_nb(nb, journal_path=jp, require_credential=False)
    ck('反例④关凭据要求 → 只做顺序约束（旧 nb 兼容）', len(rep) == 0,
       str(rep.to_dict('records'))[:120])

    # 假阳性回归：标题行与十六进制 id 不该被当成待溯源数字
    nb = NB([mkcell(s1, stream_out('ok'), cred),
             mkcell('## 4.2 结果\n内核 d91dd711 用 rt2 复核，匹配率 62.97%。', ctype='markdown')])
    rep0 = rt.check_numbers_nb(nb, journal_path=jp)
    rep1 = rt.check_numbers_nb(nb, journal_path=jp, require_credential=False)
    nums = set(rep0['数字']) if len(rep0) else set()
    ck('假阳性回归：标题 4.2 与 id 碎片 91/711 未被误报',
       not ({'4.2', '91', '711'} & nums), f'误报={sorted(nums)}')
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('\n===== T6  历史 notebook + 改造前旧格式日志（不得崩、不得假通过）=====')
W = os.path.expanduser(r'~/workspace/audit_jobs/<示例作业目录>')
nb_path = os.path.join(W, 'audit_notebook.ipynb')
j_path = os.path.join(W, 'guard_journal.log')
if os.path.exists(nb_path) and os.path.exists(j_path):
    import nbformat
    nb = nbformat.read(nb_path, as_version=4)
    rt._STATE['guard'] = None
    okc, badc, statc = rt.guard_chain_verify(j_path)
    n = len([1 for x in open(j_path, encoding='utf-8') if x.strip()])
    ck('旧日志全部计为"不可验证"，不假装通过',
       statc.get('旧格式不可验证') == n and statc.get('可验证') == 0,
       f'{statc} / 文件共 {n} 条')
    rep = rt.guard_verify(nb, journal_path=j_path)
    has_unable = bool(len(rep)) and bool(rep['说明'].str.contains('无法进行').any())
    ck('guard_verify 在旧日志上如实报"凭据检查无法进行"', has_unable)
    ck('guard_verify 未把旧日志判成"通过 ✓"',
       not (len(rep) == 0), f'{len(rep)} 条需解释')
    rep2 = rt.check_numbers_nb(nb, journal_path=j_path)
    ck('check_numbers_nb 在旧 notebook 上不崩，判定只可能是无源/源缺凭据',
       isinstance(rep2, pd.DataFrame)
       and (len(rep2) == 0 or set(rep2['判定']) <= {'无源', '源缺凭据'}),
       f'{len(rep2)} 条待解释')
    ncode = sum(1 for c in nb.cells if c.cell_type == 'code')
    creds = [(i, (c.get('metadata', {}) or {}).get('guard'))
             for i, c in enumerate(nb.cells)
             if c.cell_type == 'code' and (c.get('metadata', {}) or {}).get('guard')]
    # 原先这里断言 ncred == 0（"改造前生成"）—— 那是个**时点事实**，段3a 正当加了 33 个凭据后就假了。
    # 拿会演进的生产产物当固定断言是测试设计缺陷。改成断言这条用例真正想守的**反伪造性质**：
    # 凡带凭据的格，其 src_hash 必须能在段3 新日志里查到；查不到 = 伪造。
    import json as _json
    j3 = os.path.join(W, 'guard_journal.段3.log')
    if not creds:
        ck(f'{ncode} 个 code 格尚无凭据（与"机制上线前生成"一致）', True, 'creds=0')
    elif os.path.exists(j3):
        known = {_json.loads(l).get('src_hash')
                 for l in open(j3, encoding='utf-8') if l.strip()}
        forged = [i for i, g in creds
                  if (g.get('src_hash') if isinstance(g, dict) else None) not in known]
        ck(f'带凭据的 {len(creds)}/{ncode} 格，src_hash 全部可在段3新日志查到（无伪造）',
           not forged, f'查无此 src_hash 的格序号: {forged[:10]}')
    else:
        ck('有凭据但缺段3日志 → 无法做反伪造校验', False, f'creds={len(creds)}')
else:
    ck('历史产物存在', False, f'缺 {nb_path} 或 {j_path}')

print('\n===== T7  compliance_check：向后兼容 + nb 分支拦截 =====')
tmp = tempfile.mkdtemp(prefix='rt_cc_')
try:
    jp = os.path.join(tmp, 'j.jsonl')
    s1 = 'print(match_rate)'
    r1 = mkrec(1, s1, 'GENESIS')
    write_journal(jp, [r1])
    rt._STATE['guard'] = None
    cred = {'seq': 1, 'src_hash': r1['src_hash'], 'kernel_id': 'k1'}
    rec = rt.make_record([('日期基准不一致', 'window_schedule 扫 ±0/1/3/7/14/30',
                           'cell#12', '匹配率 62.97', '已解决')])
    ck('make_record 过 check_record', rt.check_record(rec) == [], str(rt.check_record(rec)))
    # log 必须含 concl 里的每个数字（含参数 ±3 的 3），否则旧 check_numbers 会先拦下 ——
    # 那不是本组要测的东西。这一条本身就是铁律 4 的体现：参数也得有出处。
    log = ['窗口 ±3 天 匹配率 62.97']
    concl = '正式口径 ±3 天匹配率 62.97。'

    # ① 旧签名（不传 nb）必须照旧工作
    try:
        rt.compliance_check(concl, log, rec)
        ck('向后兼容：旧签名不传 nb 仍通过', True)
    except Exception as e:
        ck('向后兼容：旧签名不传 nb 仍通过', False, f'{type(e).__name__}: {e}')

    # ② 传 nb 且每格带凭据 → 通过
    nb = NB([mkcell(s1, stream_out('匹配率 62.97'), cred),
             mkcell('**结果解读**: 匹配率 62.97。', ctype='markdown')])
    try:
        rt.compliance_check(concl, log, rec, nb=nb, journal_path=jp)
        ck('nb 分支：全部带凭据 → 通过', True)
    except AssertionError as e:
        ck('nb 分支：全部带凭据 → 通过', False, str(e)[:110])

    # ③ 反例：markdown 里有个只在 bash 里算过的数字 → 必须 assert 拦截
    nb = NB([mkcell(s1, stream_out('匹配率 62.97'), cred),
             mkcell('**结果解读**: 匹配率 62.97，未解释金额 5,725,069,172.37 元。',
                    ctype='markdown')])
    try:
        rt.compliance_check(concl, log, rec, nb=nb, journal_path=jp)
        ck('反例：绕过路径数字 → compliance_check 拦截', False, '竟然放行了！')
    except AssertionError as e:
        ck('反例：绕过路径数字 → compliance_check 拦截', '无合格来源' in str(e), str(e)[:110])

    # ④ 反例：格子缺凭据 → 守护硬问题拦截
    nb = NB([mkcell(s1, stream_out('匹配率 62.97'), None),
             mkcell('**结果解读**: 匹配率 62.97。', ctype='markdown')])
    try:
        rt.compliance_check(concl, log, rec, nb=nb, journal_path=jp)
        ck('反例：缺凭据 → compliance_check 拦截', False, '竟然放行了！')
    except AssertionError as e:
        ck('反例：缺凭据 → compliance_check 拦截', '硬问题' in str(e), str(e)[:110])

    # ⑤ strict_nb=False → 只报告不拦截
    try:
        rt.compliance_check(concl, log, rec, nb=nb, journal_path=jp, strict_nb=False)
        ck('strict_nb=False → 只报告不拦截', True)
    except AssertionError as e:
        ck('strict_nb=False → 只报告不拦截', False, str(e)[:110])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ T11 v2.1.2：紧凑读视图 / 图哈希命名 / 信任清单（每条性质配反证） ============
import re
import nbformat as _nbf
import matplotlib
matplotlib.use('Agg')

tmp2 = tempfile.mkdtemp(prefix='rt_v212_')
try:
    nb = _nbf.v4.new_notebook()
    m1 = _nbf.v4.new_markdown_cell('# 标题\n\n意图文字')
    c1 = _nbf.v4.new_code_cell('x = 1')
    c1.metadata['guard'] = {'rec_hash': 'deadbeef', 'src_hash': 'a' * 16}
    c1.execution_count = 7
    c1.outputs = [_nbf.v4.new_output('stream', text='普通输出')]
    c2 = _nbf.v4.new_code_cell('long_out = 1')
    secret = 'ZZTOP' + 'Q' * 400          # 大文本输出：outline 绝不能带回它
    c2.outputs = [_nbf.v4.new_output('stream', text=secret)]
    c3 = _nbf.v4.new_code_cell('plot code')
    c3.outputs = [_nbf.v4.new_output('display_data',
                                     data={'image/png': 'iVBORw0KGgo' + 'A' * 500})]
    nb.cells = [m1, c1, c2, c3]
    p2 = os.path.join(tmp2, 't.ipynb')
    _nbf.write(nb, p2)

    rows = rt.nb_outline(p2)
    ck('T11 outline 一格一行（4 格 → 4 行）', len(rows) == 4)
    ck('T11 outline 不含大文本输出内容（外部化性质）',
       not any(('ZZTOP' in r or 'QQQQ' in r) for r in rows), '|'.join(rows)[:120])
    ck('T11 outline 不含图片 base64', not any('iVBORw0KGgo' in r for r in rows))
    ck('T11 outline 图片格标了类型与大小',
       any('display_data:png:' in r for r in rows), '|'.join(rows)[:160])
    ck('T11 outline 凭据格与非凭据 code 格标记不同（非恒真证明）',
       any('✓g' in r for r in rows) and any('·' in r for r in rows))
    got = rt.nb_cell_dump(p2, 2, part='out')
    ck('T11 dump 能取回被外部化的输出文本', 'ZZTOP' in got)
    ck('T11 dump 截断生效且如实报全长', rt.nb_cell_dump(p2, 2, part='out', max_chars=50).endswith('）'))
    try:
        rt.nb_cell_dump(p2, 0, part='nope')
        ck('T11 dump 非法 part 报错（拒绝静默）', False)
    except ValueError:
        ck('T11 dump 非法 part 报错（拒绝静默）', True)

    import matplotlib.pyplot as _plt
    fig = _plt.figure(figsize=(3, 2)); _plt.plot([1, 2, 3], [1, 4, 9])
    out1, pth1 = rt.fig_payload(fig, path=tmp2, close=True)
    sha1 = out1['metadata']['rt_fig']['sha8']
    ck('T11 fig_payload 目录路径 → fig_<sha8>.png 且文件存在',
       os.path.basename(pth1) == 'fig_%s.png' % sha1 and os.path.exists(pth1))
    fig = _plt.figure(figsize=(3, 2)); _plt.plot([1, 2, 3], [1, 4, 9])
    out2, pth2 = rt.fig_payload(fig, path=tmp2, close=True)
    ck('T11 同内容同文件名（幂等、不产第二份）',
       os.path.basename(pth2) == 'fig_%s.png' % sha1
       and out2['metadata']['rt_fig']['sha8'] == sha1)
    fig = _plt.figure(figsize=(3, 2)); _plt.plot([1, 2, 3], [9, 4, 1])
    out3, pth3 = rt.fig_payload(fig, path=tmp2, close=True)
    sha3 = out3['metadata']['rt_fig']['sha8']
    ck('T11 不同内容不同 sha8（哈希判别真在起作用）', sha3 != sha1)
    ck('T11 图字节数记进元数据（>0 才可能对）',
       out1['metadata']['rt_fig']['bytes'] > 1000)

    man = rt.trust_manifest()
    ck('T11 manifest 字段齐全',
       {'工具箱路径', '工具箱SHA8', '工具箱版本', 'python', 'python路径',
        'kernel_id', '内核cwd', '内核核对'} <= set(man))
    ck('T11 manifest 版本号与 _RT_VERSION 一致且形如 x.y.z（性质断言，不锁时点版本）',
       man['工具箱版本'] == rt._RT_VERSION
       and re.fullmatch(r'\d+\.\d+\.\d+', rt._RT_VERSION) is not None)
    ck('T11 manifest 工具箱 SHA8 是 8 位十六进制',
       len(man['工具箱SHA8']) == 8 and all(c in '0123456789abcdef' for c in man['工具箱SHA8']))
    ckp = os.path.join(tmp2, 'ck.json')
    with open(ckp, 'w', encoding='utf-8') as f:
        json.dump({'schema': 'rt-checkpoint/1',
                   'kernel_id': 'aaaa1111-2222-3333-4444-555566667777'}, f)
    man2 = rt.trust_manifest(checkpoint_path=ckp)
    ck('T11 manifest 换内核被如实标注', '换过内核' in man2['内核核对'])
    with open(ckp, 'w', encoding='utf-8') as f:
        json.dump({'schema': 'rt-checkpoint/1', 'kernel_id': rt._kernel_id()}, f)
    man3 = rt.trust_manifest(checkpoint_path=ckp)
    ck('T11 manifest 同内核报一致（非恒真证明）', man3['内核核对'] == '一致 ✓')
    man4 = rt.trust_manifest(checkpoint_path=os.path.join(tmp2, 'nope.json'))
    ck('T11 manifest 无档时如实说首开', '首' in man4['内核核对'])

    # load_checkpoint 摘要里的内核核对（换内核可见、同内核报一致）
    rt.reset_state()
    rt.register_table('T', pd.DataFrame({'a': [1, 2]}))
    rt._STATE['mode'] = 'test'
    ckp2 = os.path.join(tmp2, 'ck2.json')
    rt.save_checkpoint(ckp2, mode='test', next_plan='x')
    rt.reset_state()
    s_ok = rt.load_checkpoint(ckp2, dfs={'T': pd.DataFrame({'a': [1, 2]})})
    ck('T11 load_checkpoint 同内核 → 一致 ✓', s_ok['内核核对'] == '一致 ✓')
    with open(ckp2, encoding='utf-8') as f:
        ck2 = json.load(f)
    ck2['kernel_id'] = 'bbbb2222-3333-4444-5555-666677778888'
    with open(ckp2, 'w', encoding='utf-8') as f:
        json.dump(ck2, f, ensure_ascii=False)
    rt.reset_state()
    s_sw = rt.load_checkpoint(ckp2, dfs={'T': pd.DataFrame({'a': [1, 2]})})
    ck('T11 load_checkpoint 换内核 → 摘要可见「换过内核」', '换过内核' in s_sw['内核核对'])
finally:
    shutil.rmtree(tmp2, ignore_errors=True)


# ----------------------------------------------------------------------
# T12（v2.1.3）：多表关联 / 派生表原语 —— join_tables 六项纪律 + id_collision
#      + gap_detect + stratify + aging。
#      关键反例（证明这些校验不是恒真的装饰）：
#        · pd.merge 被篡改成少返回一行 → 双实现必须抓到
#        · 基数声明 1:1 而实测 1:N → 必须抛（"证实/证否"真在拦）
#        · max_explosion 超限 → 必须抛
#        · mask=False 才出明文 → 证明掩码真在起作用
#        · 跨段编号不分组 → 必须报出假断号；分组后消失 → 证明 prefix_col 有效
# ----------------------------------------------------------------------
tmp3 = tempfile.mkdtemp(prefix='rt_t12_')
try:
    rt.reset_state()

    # 基础数据：左=合同台账 10 份；右=付款记录，只覆盖 6 份，其中 C001 有 3 笔 → 1:N
    L = pd.DataFrame({'合同号': [f'C{i:03d}' for i in range(1, 11)],
                      '合同金额': [100000 * i for i in range(1, 11)]})
    R = pd.DataFrame({'合同号': ['C001', 'C001', 'C001', 'C002', 'C003', 'C004', 'C005', 'C006'],
                      '付款额': [30000, 20000, 50000, 10000, 5000, 7000, 8000, 9000]})

    # ① 1:N 关联：基数如实、爆炸倍数 > 1、行数符合 left join 语义
    r1 = rt.join_tables(L, R, on='合同号', how='left', name='合同_付款', quiet=True)
    ck('T12 join_tables 1:N 基数判定正确', r1['基数'] == '1:N', f"实测 {r1['基数']}")
    ck('T12 join_tables 行数 == 配对 8 + 左未匹配 4', r1['行数'] == 12, f"行数 {r1['行数']}")
    ck('T12 join_tables 爆炸倍数 == 行数/左行数 且 > 1',
       r1['爆炸倍数'] > 1 and abs(r1['爆炸倍数'] - r1['行数'] / 10) < 1e-9)
    ck('T12 join_tables 匹配键数如实', r1['匹配键数'] == 6, f"{r1['匹配键数']}")

    # ② 未匹配率如实：右表只覆盖 6 份合同 → 左未匹配 4 行 / 40%
    ck('T12 join_tables 左未匹配行数与占比如实',
       r1['左未匹配'] == 4 and r1['左未匹配占比%'] == 40.0,
       f"{r1['左未匹配']} 行 / {r1['左未匹配占比%']}%")
    ck('T12 join_tables 未匹配行原样返回（洞看得见）', len(r1['未匹配_左']) == 4)
    ck('T12 join_tables inner 模式不产生 left_only',
       rt.join_tables(L, R, on='合同号', how='inner', quiet=True)['左未匹配'] == 0)
    ck('T12 join_tables outer 模式两侧未匹配都报',
       (lambda o: o['左未匹配'] == 4 and o['右未匹配'] == 0)(
           rt.join_tables(L, R, on='合同号', how='outer', quiet=True)))

    # ③ 基数声明证否（预期 vs 实测，不是装饰）
    try:
        rt.join_tables(L, R, on='合同号', expect_cardinality='1:1', quiet=True)
        ck('T12 基数声明错必须抛（反例）', False, '声明 1:1 实测 1:N 却放过了')
    except ValueError as e:
        ck('T12 基数声明错必须抛（反例）', '基数与声明不符' in str(e))
    ok11 = rt.join_tables(L, L.rename(columns={'合同金额': '金额2'}), on='合同号',
                          expect_cardinality='1:1', quiet=True)
    ck('T12 基数声明对 → 证实且行数与倍数不变',
       ok11['基数是否证实'].startswith('证实') and ok11['行数'] == 10
       and ok11['爆炸倍数'] == 1.0)
    try:
        rt.join_tables(L, R, on='合同号', expect_cardinality='1对多', quiet=True)
        ck('T12 非法基数写法必须抛（反例）', False)
    except ValueError as e:
        ck('T12 非法基数写法必须抛（反例）', 'expect_cardinality 只能是' in str(e))

    # ④ 行数爆炸护栏
    try:
        rt.join_tables(L, R, on='合同号', how='left', max_explosion=1.1, quiet=True)
        ck('T12 max_explosion 超限必须抛（反例）', False, '1.2 倍 > 1.1 上限却放过了')
    except ValueError as e:
        ck('T12 max_explosion 超限必须抛（反例）', '行数爆炸' in str(e))

    # ⑤ 键类型不一致被报出，且规范化后仍能匹配（否则就是"静默 0 匹配"）
    L2 = L.copy()
    L2['合同号'] = [int(c[1:]) for c in L['合同号']]                          # int64
    R2 = R.copy()
    R2['合同号'] = [c.replace('C', '').lstrip('0') or '0' for c in R['合同号']]  # 文本
    r2 = rt.join_tables(L2, R2, on='合同号', quiet=True)
    ck('T12 键类型不一致被报出', r2['键类型不一致'] != '无', f"{r2['键类型不一致']}")
    ck('T12 类型不一致但同值 → 仍匹配上（不是静默 0 匹配）', r2['匹配键数'] == 6,
       f"{r2['匹配键数']}")

    # ⑥ 空值键如实报出
    L3 = L.copy()
    L3.loc[0, '合同号'] = None
    ck('T12 左键空值行数如实', rt.join_tables(L3, R, on='合同号', quiet=True)['左键空值行'] == 1)

    # ⑦ 双实现非恒真：篡改 pd.merge 让它少返回一行 → 必须抓到
    real_pd = rt.pd

    class _Shim:
        def __getattr__(self, k):
            return getattr(real_pd, k)

        @staticmethod
        def merge(*a, **kw):
            out = real_pd.merge(*a, **kw)
            return out.iloc[:-1] if len(out) > 1 else out

    rt.pd = _Shim()
    try:
        rt.join_tables(L, R, on='合同号', quiet=True)
        ck('T12 pd.merge 被篡改（少一行）必须被双实现抓到（反例）', False, '双实现是恒真的')
    except AssertionError as e:
        ck('T12 pd.merge 被篡改（少一行）必须被双实现抓到（反例）', '双实现不一致' in str(e))
    finally:
        rt.pd = real_pd
    ck('T12 关掉 cross_check 就如实记录"未做"（不假装验过）',
       '未做' in rt.join_tables(L, R, on='合同号', cross_check=False, quiet=True)['双实现'])

    # ⑧ 派生表注册 / 覆盖矩阵 / 落盘指纹 / 口径声明
    ck('T12 派生表已注册进 tables', '合同_付款' in rt._STATE['tables'])
    ck('T12 派生表已建覆盖矩阵键', '合同_付款' in rt._STATE['seen'])
    rt.join_tables(L, R, on='合同号', name='不该出现', register=False, quiet=True)
    ck('T12 register=False 时不注册', '不该出现' not in rt._STATE['tables'])
    p_csv = os.path.join(tmp3, 'derived.csv')
    r4 = rt.join_tables(L, R, on='合同号', save_csv=p_csv, name='落盘表', quiet=True)
    ck('T12 save_csv 落盘且指纹含 rows/cols_hash',
       os.path.exists(p_csv) and r4['指纹']['rows'] == r4['行数']
       and len(r4['指纹']['cols_hash']) == len(rt._guard_h('x'))
       and all(c in '0123456789abcdef' for c in r4['指纹']['cols_hash']))
    ck('T12 口径声明原样带回', rt.join_tables(
        L, R, on='合同号', declare={'金额口径': '不含税'}, quiet=True)['口径声明']['金额口径'] == '不含税')
    ck('T12 复合键可用', rt.join_tables(
        L.assign(年=2024), R.assign(年=2024), on=['合同号', '年'], quiet=True)['行数'] == 12)

    # ⑨ id_collision：撞中 + 掩码（敏感值不得明文出现在输出里）
    idn = '110101199001010015'
    T_sub = pd.DataFrame({'分包商': ['甲公司'], '现场负责人身份证号': [idn],
                          '联系电话': ['13800138000']})
    T_emp = pd.DataFrame({'员工姓名': ['张三'], '身份证号': [idn], '部门': ['采购部']})
    col = rt.id_collision({'分包商联系人表': T_sub, '员工信息表': T_emp}, quiet=True)
    ck('T12 id_collision 撞中同一身份证号', len(col['撞库结果']) >= 1
       and int(col['撞库结果']['共同值数'].max()) >= 1)
    dumped = col['撞库结果'].to_string() + col['明细'].to_string()
    ck('T12 id_collision 输出已掩码（完整身份证号不得出现）',
       idn not in dumped and '*' in dumped)
    ck('T12 mask=False 才出明文（反例：证明掩码真在起作用）',
       idn in rt.id_collision({'a': T_sub, 'b': T_emp}, mask=False,
                              quiet=True)['撞库结果'].to_string())
    ck('T12 id_collision 明细给出两侧笔数',
       {'A侧笔数', 'B侧笔数'} <= set(col['明细'].columns))
    ck('T12 id_collision 无重合时不报假撞库',
       len(rt.id_collision({'a': pd.DataFrame({'身份证号': ['110101199001010023']}),
                            'b': pd.DataFrame({'身份证号': ['110101199001010031']})},
                           quiet=True)['撞库结果']) == 0)
    try:
        rt.id_collision({'x': pd.DataFrame({'无标识列': [1, 2]}),
                         'y': pd.DataFrame({'也无': [3]})}, quiet=True)
        ck('T12 无候选标识列必须抛（反例）', False)
    except ValueError as e:
        ck('T12 无候选标识列必须抛（反例）', '没挑到候选标识列' in str(e))

    # ⑩ gap_detect：断号如实 + 连续时 0 断号 + 分组避免跨段假断号
    G = pd.DataFrame({'凭证号': [f'P{i:04d}' for i in [1, 2, 3, 5, 6, 9]]})
    g1 = rt.gap_detect(G, '凭证号', quiet=True)
    ck('T12 gap_detect 断号数与清单如实',
       g1['断号数'] == 3 and set(g1['断号清单']) == {4, 7, 8}, f"{g1['断号清单']}")
    ck('T12 gap_detect 断号压缩成区间', g1['断号区间压缩'] == ['4', '7-8'],
       f"{g1['断号区间压缩']}")
    ck('T12 gap_detect 连续编号 → 0 断号（反例对照）',
       rt.gap_detect(pd.DataFrame({'凭证号': [f'P{i:04d}' for i in range(1, 11)]}),
                     '凭证号', quiet=True)['断号数'] == 0)
    ck('T12 gap_detect 强制声明连续性假设', '连续' in g1['假设'])
    G2 = pd.DataFrame({'凭证号': ['A001', 'A002', 'A003', 'B101', 'B102', 'B103'],
                       '类别': ['A', 'A', 'A', 'B', 'B', 'B']})
    ck('T12 不分组 → 报出跨段假断号（证明分组确实在起作用）',
       rt.gap_detect(G2, '凭证号', quiet=True)['断号数'] > 0)
    ck('T12 按 prefix_col 分组 → 假断号消失',
       rt.gap_detect(G2, '凭证号', prefix_col='类别', quiet=True)['断号数'] == 0)

    # ⑪ stratify：行数守恒 + 累计占比收敛到 100 + 固定边界分层
    S = pd.DataFrame({'金额': [100, 200, 300, 400, 500, 600, 700, 800],
                      '付款额': [10, 20, 30, 40, 50, 60, 70, 80]})
    st = rt.stratify(S, '金额', amount_col='付款额', q=4, quiet=True)
    ck('T12 stratify 行数守恒（各层合计 == 总行数）', int(st['行数'].sum()) == len(S))
    ck('T12 stratify 累计金额占比末行 == 100',
       abs(float(st['累计金额占比%'].iloc[-1]) - 100) < 0.05,
       f"{st['累计金额占比%'].iloc[-1]}")
    ck('T12 stratify 金额占比合计 ≈ 100', abs(float(st['金额占比%'].sum()) - 100) < 0.5)
    # 真内核实测过的回归：先 round 再 cumsum 会让末行变成 100.01
    MANY = pd.DataFrame({'金额': list(range(1, 301)), '付': [i * 1.0037 for i in range(1, 301)]})
    for _b, _lab in (([0, 75, 150, 225, 300], None), (None, None)):
        _s = rt.stratify(MANY, '金额', amount_col='付', q=4,
                         **({'bins': _b} if _b else {}), quiet=True)
        ck(f'T12 stratify 累计末行恰为 100.00（bins={bool(_b)}）',
           abs(float(_s['累计金额占比%'].iloc[-1]) - 100.0) < 1e-9,
           f"{_s['累计金额占比%'].iloc[-1]}")
    stb = rt.stratify(S, '金额', bins=[0, 300, 600, 900], quiet=True)
    ck('T12 stratify 固定边界（审批阈值）分层正确',
       len(stb) == 3 and int(stb['行数'].iloc[0]) == 3, f"{stb['行数'].tolist()}")
    stl = rt.stratify(S, '金额', bins=[0, 300, 600, 900],
                      labels=['低', '中', '高'], quiet=True)
    ck('T12 stratify labels 生效（层名是业务语言，不是区间串）',
       stl['层'].tolist() == ['低', '中', '高'], f"{stl['层'].tolist()}")
    try:
        rt.stratify(S, '金额', bins=[0, 300, 600, 900], labels=['低', '高'], quiet=True)
        ck('T12 labels 个数与层数不符必须抛（反例）', False, '错位的层名比报错更危险')
    except ValueError as e:
        ck('T12 labels 个数与层数不符必须抛（反例）', 'labels 个数' in str(e))

    # ⑫ aging：参考日来源如实 + 显式 ref_date 真改变结果 + 坏日期不抛
    A = pd.DataFrame({'日期': ['2024-01-01', '2024-06-01', '2024-12-01'],
                      '金额': [100, 200, 300]})
    a1 = rt.aging(A, '日期', amount_col='金额', quiet=True)
    ck('T12 aging 默认参考日取数据内最大日（不是 today）', '数据内最大日期' in a1['参考日来源'])
    a2 = rt.aging(A, '日期', amount_col='金额', ref_date='2025-12-31', quiet=True)
    ck('T12 aging 显式 ref_date 真改变账龄（证明参考日在起作用）',
       a2['参考日来源'].startswith('调用方指定')
       and float(a2['加权平均账龄']) > float(a1['加权平均账龄']))
    ck('T12 aging 分档笔数守恒', int(a1['表']['笔数'].sum()) == len(A))
    a3 = rt.aging(pd.DataFrame({'日期': ['2024-01-01', 'not-a-date', None],
                                '金额': [1, 2, 3]}), '日期', amount_col='金额', quiet=True)
    ck('T12 aging 无效/缺失日期不抛且如实报缺失行', a3['日期缺失行'] == 2,
       f"{a3['日期缺失行']}")
    # ⑬ outer 关联不得丢右表独有行的键值（数据损失回归）
    L4 = pd.DataFrame({'合同号': ['C001', 'C002'], '金额': [10, 20]})
    R4 = pd.DataFrame({'合同号': ['C002', 'C999'], '付款': [5, 7]})
    o = rt.join_tables(L4, R4, on='合同号', how='outer', quiet=True)
    ck('T12 outer 关联右表独有行保住键值（不得退化成 nan）',
       set(o['表']['合同号']) == {'C001', 'C002', 'C999'}
       and bool(o['表']['合同号'].notna().all()), f"{o['表']['合同号'].tolist()}")
    ck('T12 outer 关联左表独有行同样保住键值（对称）',
       set(rt.join_tables(R4, L4, on='合同号', how='outer', quiet=True)['表']['合同号'])
       == {'C001', 'C002', 'C999'})
    ck('T12 outer 关联右表独有行的左侧列为空（如实，不填假值）',
       bool(o['表'].loc[o['表']['合同号'] == 'C999', '金额'].isna().all()))

    # ⑭ 铁律 5：金额不得以科学计数法出现在输出里
    import contextlib
    BIG = pd.DataFrame({'金额': [1_200_000.0, 2_300_000.0, 860_000.0, 450_000.0],
                        '付': [1.0, 2.0, 3.0, 4.0]})
    for fn in ('stratify', 'aging'):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            if fn == 'stratify':
                rt.stratify(BIG, '金额', amount_col='付', q=2)
            else:
                rt.aging(BIG.assign(日期=['2024-01-01', '2024-03-01', '2024-06-01',
                                        '2024-09-01']), '日期', amount_col='金额')
        txt = buf.getvalue()
        ck(f'T12 {fn} 输出无科学计数法（铁律 5）', 'e+' not in txt.lower(),
           [l for l in txt.splitlines() if 'e+' in l.lower()][:2])
        ck(f'T12 {fn} 输出金额带千分位（可读）', ',' in txt)
finally:
    shutil.rmtree(tmp3, ignore_errors=True)


# ----------------------------------------------------------------------
# T13（v2.1.4）：JE 凭证测试族 —— je_map_cols / je_profile / je_tests / je_score
#      26 项测试四家族 + 前置完整性闸 + 复合评分。
#      本块每条断言都先在合成数据上实测过（_t13_explore.py / _t13_probe15.py），
#      不写"应该是"的断言。关键反例（证明这些闸不是恒真的装饰）：
#        · 干净表跑 26 项 → 命中总行数必须为 0（不逢表就报警）
#        · 篡改会计年度 / 埋不平衡凭证 → 检查②①必须抓到（不恒假）
#        · 缺凭证编号的表 → je_map_cols 在 quiet=True 下也必须抛（补丁⑩）
#        · quiet=True 与 quiet=False 返回的键与数值必须一致（补丁⑩：
#          原实现把三项完整性检查整块包在 if not quiet 里，quiet 下一项都没查
#          却返回四个键，调用方会误读成"检查通过"）
#        · 合计行删掉/保留 → total_rows 必须 0↔1 变化
#        · 评分总体必须只含手工凭证，合计行键 '||' 不得出现（补丁⑫）
#        · low_disc_rate 阈值调高 → 低区分度清单必须变空（证明阈值真在起作用）
#        · mask_names=True 时 '（空）' 占位符必须原样保留（补丁⑭：
#          U7 的证据本体就是"审核人为空"，掩成 '（**' 等于毁证）
#        · _je_fmt + disable_numparse 不得抛错、凭证编号不得被改成 600,000,004.00
#          （补丁⑥⑦：tabulate 的 maxcolwidths 与千分位字符串不兼容）
# ----------------------------------------------------------------------
JE_MT = ['SA', 'AB', 'AA']          # SAP 常见手工凭证类型；**未与该账套配置核对，是假设**


def _je_row(no, typ, pd_, dd, acct, adesc, dr, cr, maker='U01', appr='U02',
            fy='2023', party='', rev='', attr=None, desc='费用报销'):
    return dict(公司代码='9569', 会计年度=fy, 凭证编号=no, 凭证类型=typ,
                过帐日期=pd_, 凭证日期=dd, 审核日期=pd_, 科目编号=acct,
                科目描述=adesc, 借方本币=dr, 货方本币=cr, 总计=dr - cr,
                摘要=desc, 制单人=maker, 审核人=appr, 记账人='U03',
                贸易伙伴名称=party, 冲销凭证号=rev, 关联方属性=attr)


def _mk_je(dirty=True, total_row=True):
    """合成序时账。干净版：20 张 JA 自动凭证、借贷成对平衡、制单/审核分离。"""
    rows = []
    for i in range(20):
        d = f'2023-03-{(i % 18) + 5:02d}'
        rows.append(_je_row(f'15000{i:05d}', 'JA', d, d, '6602010000',
                            '管理费用-办公费', 1000.0 + i, 0.0))
        rows.append(_je_row(f'15000{i:05d}', 'JA', d, d, '1002010000',
                            '银行存款-工行', 0.0, 1000.0 + i))
    if not dirty:
        return pd.DataFrame(rows)
    # ① U2 自审自批（制单人=审核人）
    rows.append(_je_row('15001000001', 'SA', '2023-05-10', '2023-05-10', '6602020000',
                        '管理费用-差旅费', 88000.0, 0.0, 'U09', 'U09', desc='差旅报销'))
    rows.append(_je_row('15001000001', 'SA', '2023-05-10', '2023-05-10', '1002010000',
                        '银行存款-工行', 0.0, 88000.0, 'U09', 'U09', desc='差旅报销'))
    # ② U7 审核人为空
    rows.append(_je_row('15001000002', 'SA', '2023-05-11', '2023-05-11', '6602030000',
                        '管理费用-业务招待', 66000.0, 0.0, 'U05', None, desc='招待费'))
    rows.append(_je_row('15001000002', 'SA', '2023-05-11', '2023-05-11', '1002010000',
                        '银行存款-工行', 0.0, 66000.0, 'U05', None, desc='招待费'))
    # ③ T1 跨期 + T5 滞后（凭证日 1 月、过帐日 2 月）
    rows.append(_je_row('15001000003', 'SA', '2023-02-06', '2023-01-05', '6601010000',
                        '销售费用-广告费', 250000.0, 0.0, 'U06', desc='广告费'))
    rows.append(_je_row('15001000003', 'SA', '2023-02-06', '2023-01-05', '2202010000',
                        '应付账款-广告公司', 0.0, 250000.0, 'U06', desc='广告费'))
    # ④ A5 方向反常：主营业务收入被借记
    rows.append(_je_row('15001000004', 'SA', '2023-06-15', '2023-06-15', '6001010000',
                        '主营业务收入-租金', 500000.0, 0.0, 'U07', desc='租金冲减'))
    rows.append(_je_row('15001000004', 'SA', '2023-06-15', '2023-06-15', '1122010000',
                        '应收账款-租户A', 0.0, 500000.0, 'U07', desc='租金冲减'))
    # ⑤ 红字（负数）分录：借贷发生额口径的分水岭
    rows.append(_je_row('15001000005', 'SA', '2023-07-20', '2023-07-20', '6702030000',
                        '信用减值损失-坏账', -120000.0, 0.0, 'U08', desc='坏账红字冲回'))
    rows.append(_je_row('15001000005', 'SA', '2023-07-20', '2023-07-20', '1231020100',
                        '坏账准备-应收', 0.0, -120000.0, 'U08', desc='坏账红字冲回'))
    # ⑥ 不平衡凭证：借 1000 / 贷 900
    rows.append(_je_row('15001000006', 'SA', '2023-08-08', '2023-08-08', '6602010000',
                        '管理费用-办公费', 1000.0, 0.0, desc='不平衡测试'))
    rows.append(_je_row('15001000006', 'SA', '2023-08-08', '2023-08-08', '1002010000',
                        '银行存款-工行', 0.0, 900.0, desc='不平衡测试'))
    # ⑦ C5 冻结主体对手方
    rows.append(_je_row('15001000007', 'SA', '2023-09-09', '2023-09-09', '1122020000',
                        '应收账款-租户B', 77000.0, 0.0, 'U04',
                        party='（冻结）某某贸易有限公司', desc='冻结主体往来'))
    rows.append(_je_row('15001000007', 'SA', '2023-09-09', '2023-09-09', '6001020000',
                        '主营业务收入-物业', 0.0, 77000.0, 'U04',
                        party='（冻结）某某贸易有限公司', desc='冻结主体往来'))
    if total_row:
        # ⑧ 合计行：标识字段全空但金额非零（历史项目真数据实测形态）
        rows.append(dict(公司代码=None, 会计年度=None, 凭证编号=None, 凭证类型=None,
                         过帐日期=None, 凭证日期=None, 审核日期=None, 科目编号=None,
                         科目描述=None, 借方本币=999999.0, 货方本币=999999.0, 总计=0.0,
                         摘要='合计', 制单人=None, 审核人=None, 记账人=None,
                         贸易伙伴名称=None, 冲销凭证号=None, 关联方属性=None))
    return pd.DataFrame(rows)


JE, JEC = _mk_je(True), _mk_je(False)
ck('T13 合成序时账：脏表含合计行、干净表不含', len(JE) == 55 and len(JEC) == 40,
   f'{len(JE)}/{len(JEC)}')

# ═══ ① je_map_cols：角色映射 ═══
JM = rt.je_map_cols(JE, quiet=True)
ck('T13 角色映射：错别字列名「货方本币」仍映射到 credit',
   JM.get('credit') == '货方本币', JM.get('credit'))
ck('T13 角色映射：借方本币/总计/凭证编号/科目编号 各就各位',
   (JM.get('debit'), JM.get('amount'), JM.get('doc_no'), JM.get('acct'))
   == ('借方本币', '总计', '凭证编号', '科目编号'))
ck('T13 _unmapped 无条件存在（quiet 下也有，否则调用方误判"无缺失"）',
   '_unmapped' in JM and 'entry_ts' in JM['_unmapped'], JM.get('_unmapped'))
ck('T13 cols= 显式覆盖优先于自动映射',
   rt.je_map_cols(JE, cols={'amount': '借方本币'}, quiet=True)['amount'] == '借方本币')
_cols_before, _n_before = list(JE.columns), len(JE)
rt.je_map_cols(JE, quiet=True)
ck('T13 je_map_cols 不修改原表（列名与行数都不变）',
   list(JE.columns) == _cols_before and len(JE) == _n_before)

# 反例：缺凭证编号必须抛，且 quiet=True 下也抛（补丁⑩）
_jnodoc = JE.drop(columns=['凭证编号'])
for _q in (False, True):
    try:
        rt.je_map_cols(_jnodoc, quiet=_q)
        ck(f'T13 缺凭证编号必须抛（quiet={_q}）', False, '必需角色缺失却放过了')
    except ValueError as e:
        ck(f'T13 缺凭证编号必须抛（quiet={_q}）', '必需角色缺失' in str(e))

# ═══ ② _je_ctx：合计行、手工口径、红字 ═══
JC = rt._je_ctx(JE, JM, manual_types=JE_MT)
ck('T13 合计行被识别（标识全空但金额非零）', int(JC['total_rows'].sum()) == 1)
ck('T13 合计行从手工总体剔除（manual 不含它）', int(JC['manual'].sum()) == 14,
   int(JC['manual'].sum()))
_JC0 = rt._je_ctx(_mk_je(True, total_row=False), JM, manual_types=JE_MT)
ck('T13 反例：删掉合计行 → total_rows 归零（证明识别非恒真）',
   int(_JC0['total_rows'].sum()) == 0 and int(_JC0['manual'].sum()) == 14)
ck('T13 声明 manual_types → 口径如实记录声明来源',
   '调用方声明' in JC['manual_src'], JC['manual_src'][:40])
_JCnd = rt._je_ctx(JE, JM)
ck('T13 未声明 manual_types → 必须报"口径缺陷"（不得静默全量当手工）',
   '口径缺陷' in _JCnd['manual_src'], _JCnd['manual_src'][:40])
ck('T13 科目表口径默认 2007 准则', JC.get('acct_scheme') == '2007准则')

# 红字：借贷发生额必须直接汇总借/贷列，按带符号金额正负拆会算错
_jd = pd.to_numeric(JE[JM['debit']], errors='coerce').fillna(0)
_jc = pd.to_numeric(JE[JM['credit']], errors='coerce').fillna(0)
_ja = pd.to_numeric(JE[JM['amount']], errors='coerce').fillna(0)
ck('T13 红字分录存在（负数借/贷）', int(((_jd < 0) | (_jc < 0)).sum()) == 2)
ck('T13 借方列合计 ≠ 正金额合计 → 证明按符号拆借贷是错的（补丁⑤的依据）',
   abs(float(_jd.sum()) - float(_ja[_ja > 0].sum())) > 0.01,
   f'{_jd.sum():,.2f} vs {_ja[_ja > 0].sum():,.2f}')

# ═══ ③ je_profile：三项完整性 + quiet 一致性（补丁⑩⑮）═══
JP_q = rt.je_profile(JE, manual_types=JE_MT, quiet=True)
JP_v = rt.je_profile(JE, manual_types=JE_MT, quiet=False)
_need = {'不平衡凭证数', '不平衡金额', '年度不一致行', '年度比较行数', '凭证类型分布',
         '字段缺失率', '科目大类'}
ck('T13 quiet=True 下三项完整性检查**照样执行**（补丁⑩：原实现一项都不查）',
   _need <= set(JP_q), sorted(_need - set(JP_q)))
ck('T13 quiet 与 verbose 返回的键集合一致',
   set(JP_q) == set(JP_v), f'{set(JP_v) ^ set(JP_q)}')
ck('T13 quiet 与 verbose 的关键数值一致',
   (JP_q['不平衡凭证数'], JP_q['年度不一致行'], JP_q['凭证数'])
   == (JP_v['不平衡凭证数'], JP_v['年度不一致行'], JP_v['凭证数']))
ck('T13 检查①：埋的不平衡凭证被抓到（借1000/贷900 → 差100）',
   JP_q['不平衡凭证数'] == 1 and abs(JP_q['不平衡金额'] - 100.0) < 0.01,
   f"{JP_q['不平衡凭证数']} / {JP_q['不平衡金额']}")
_JP3 = rt.je_profile(_mk_je(True, total_row=False).query('凭证编号 != "15001000006"'),
                     manual_types=JE_MT, quiet=True)
ck('T13 反例：拿掉不平衡凭证 → 检查① 归零（证明非恒真）',
   _JP3['不平衡凭证数'] == 0, _JP3['不平衡凭证数'])
_JP2 = rt.je_profile(JE.assign(会计年度=JE['会计年度'].where(
    JE['凭证编号'] != '15001000003', '2022')), manual_types=JE_MT, quiet=True)
ck('T13 检查②：篡改会计年度 → 年度不一致 2 行', _JP2['年度不一致行'] == 2,
   _JP2['年度不一致行'])
ck('T13 检查②：合计行不再被算成年度不一致（补丁⑮：NaN!=NaN 假阳性）',
   JP_q['年度不一致行'] == 0, JP_q['年度不一致行'])
ck('T13 检查②：比较行数如实排除合计行', JP_q['年度比较行数'] == 54,
   JP_q['年度比较行数'])
ck('T13 检查②：无「过帐期间」列 → 如实报 None（不静默当 0）',
   JP_q['期间不一致行'] is None)
ck('T13 检查③：未提供 tb= → 如实报"未执行"，不假装做过',
   isinstance(JP_q['勾稽科目余额表'], str) and '未执行' in JP_q['勾稽科目余额表'],
   JP_q['勾稽科目余额表'])

# 检查③：毛额 vs 净额两个口径（补丁⑦）
_TB = (JE[JE['凭证编号'].notna()].groupby('科目编号')
       .agg(借方发生额=('借方本币', 'sum'), 贷方发生额=('货方本币', 'sum')).reset_index())
_JP4 = rt.je_profile(JE, tb=_TB, tb_acct='科目编号', tb_debit='借方发生额',
                     tb_credit='贷方发生额', manual_types=JE_MT, quiet=True)
_g = _JP4['勾稽科目余额表']
ck('T13 检查③：账自相符时毛额与净额差异均为 0',
   isinstance(_g, dict) and _g['差异绝对值'] < 0.01 and _g['净额差异绝对值'] < 0.01,
   _g if isinstance(_g, str) else f"{_g['差异绝对值']}/{_g['净额差异绝对值']}")
# 反例：把余额表一个科目的贷方改小 → 毛额与净额都该报出差异
_TB2 = _TB.copy()
_TB2.loc[_TB2['科目编号'] == '1002010000', '贷方发生额'] -= 5000.0
_JP5 = rt.je_profile(JE, tb=_TB2, tb_acct='科目编号', tb_debit='借方发生额',
                     tb_credit='贷方发生额', manual_types=JE_MT, quiet=True)
_g5 = _JP5['勾稽科目余额表']
ck('T13 反例：篡改余额表 → 检查③ 报出毛额与净额差异（证明勾稽非恒真）',
   _g5['差异绝对值'] > 4999 and _g5['净额差异绝对值'] > 4999
   and _g5['不一致科目数'] >= 1,
   f"{_g5['差异绝对值']:,.2f} / {_g5['净额差异绝对值']:,.2f}")
# 红字列示口径：序时账红字记贷方、余额表净额记借方 → 毛额差但净额符
_JER = pd.DataFrame([
    _je_row('R1', 'SA', '2023-06-01', '2023-06-01', '6702030000', '信用减值损失',
            -120000.0, 0.0),
    _je_row('R1', 'SA', '2023-06-01', '2023-06-01', '1231020100', '坏账准备',
            0.0, -120000.0)])
_TBR = pd.DataFrame([{'科目编号': '6702030000', '借方发生额': -120000.0, '贷方发生额': 0.0},
                     {'科目编号': '1231020100', '借方发生额': 0.0, '贷方发生额': -120000.0}])
_JP6 = rt.je_profile(_JER, tb=_TBR, tb_acct='科目编号', tb_debit='借方发生额',
                     tb_credit='贷方发生额', manual_types=JE_MT, quiet=True)
ck('T13 检查③：红字口径一致时不误报', _JP6['勾稽科目余额表']['差异绝对值'] < 0.01,
   _JP6['勾稽科目余额表']['差异绝对值'])
# 余额表把净额记到借方列（列示口径不同）→ 毛额差、净额符
_TBR2 = pd.DataFrame([{'科目编号': '6702030000', '借方发生额': 0.0, '贷方发生额': 120000.0},
                      {'科目编号': '1231020100', '借方发生额': 120000.0, '贷方发生额': 0.0}])
_JP7 = rt.je_profile(_JER, tb=_TBR2, tb_acct='科目编号', tb_debit='借方发生额',
                     tb_credit='贷方发生额', manual_types=JE_MT, quiet=True)
_g7 = _JP7['勾稽科目余额表']
ck('T13 检查③：列示口径差异 → 毛额报差、**净额不报差**（补丁⑦的核心）',
   _g7['差异绝对值'] > 0.01 and _g7['净额差异绝对值'] < 0.01
   and _g7['仅毛额不符科目数'] == 2,
   f"毛{_g7['差异绝对值']:,.2f} 净{_g7['净额差异绝对值']:,.2f} "
   f"仅毛额{_g7['仅毛额不符科目数']}")

# ═══ ④ je_tests：26 项 ═══
ck('T13 _JE_SPEC 恰为 26 项（外部 25 项经合并改写 + 本地 2 项）',
   len(rt._JE_SPEC) == 26, len(rt._JE_SPEC))
ck('T13 四家族分布 = 时序7/金额6/科目6/过账人与审批7',
   sorted(pd.Series([v[0] for v in rt._JE_SPEC.values()]).value_counts().tolist())
   == [6, 6, 7, 7])
JR = rt.je_tests(JE, manual_types=JE_MT, quiet=True)
_H = JR['命中行数']
ck('T13 埋入的 U2 自审自批开火（制单人=审核人 2 行）', _H['U2'] == 2, _H['U2'])
ck('T13 埋入的 U7 审核人缺失开火（2 行）', _H['U7'] == 2, _H['U7'])
ck('T13 埋入的 T1 跨期过账开火（2 行）', _H['T1'] == 2, _H['T1'])
ck('T13 埋入的 T5 滞后超阈值开火（2 行）', _H['T5'] == 2, _H['T5'])
ck('T13 埋入的 A5 方向反常开火（借记收入 2 行）', _H['A5'] == 2, _H['A5'])
ck('T13 埋入的 C5 冻结主体开火（2 行）', _H['C5'] == 2, _H['C5'])
ck('T13 埋入的不平衡凭证使 C4/A4 之外的准备类调整开火', _H['C4'] >= 2, _H['C4'])
_JRC = rt.je_tests(JEC, manual_types=JE_MT, quiet=True)
ck('T13 **反例：干净表命中总行数必须为 0**（证明不逢表就报警）',
   _JRC['命中总行数'] == 0, _JRC['命中总行数'])
ck('T13 反例：干净表 26 项无一 ✓命中',
   not (_JRC['表']['状态'] == rt._JE_OK).any(),
   list(_JRC['表'].loc[_JRC['表']['状态'] == rt._JE_OK, '测试']))
_T = JR['表'].set_index('测试')
ck('T13 缺 entry_ts → T4 必须 ✗不可做 且说明缺什么（不静默跳过）',
   _T.loc['T4', '状态'] == rt._JE_NA and 'entry_ts' in _T.loc['T4', '口径/说明'])
ck('T13 未提供 metrics → T7 必须 ✗不可做 且指明须来自审计方案',
   _T.loc['T7', '状态'] == rt._JE_NA and '审计方案' in _T.loc['T7', '口径/说明'])
ck('T13 未声明 thresholds → A2/A6 必须 ✗不可做（阈值不得由分析者臆造）',
   _T.loc['A2', '状态'] == rt._JE_NA and _T.loc['A6', '状态'] == rt._JE_NA)
ck('T13 分层样本不足 n≥300 → A3 必须 ✗不可做（不得强行下 Benford 结论）',
   _T.loc['A3', '状态'] == rt._JE_NA and '300' in _T.loc['A3', '口径/说明'])
ck('T13 未提供 holidays → T3 必须 ⊘降级（用代理指标须标降级）',
   _T.loc['T3', '状态'] == rt._JE_DEG)
ck('T13 未提供 expected_posters → U1 必须 ⊘降级', _T.loc['U1', '状态'] == rt._JE_DEG)
ck('T13 不可做清单如实汇总 8 项（未覆盖范围必须能一眼看到）',
   len(JR['不可做清单']) == 8, JR['不可做清单'])
ck('T13 降级清单 = T3(缺holidays) + U1(缺expected_posters) 两项',
   len(JR['降级清单']) == 2 and {d.split()[0] for d in JR['降级清单']} == {'T3', 'U1'},
   JR['降级清单'])
# 本合成表带「关联方属性」列 → C3 能正常判定，不该降级
ck('T13 有「关联方属性」列 → C3 正常判定不降级',
   _T.loc['C3', '状态'] in (rt._JE_OK, rt._JE_NONE), _T.loc['C3', '状态'])
_JRna = rt.je_tests(JE.drop(columns=['关联方属性']), manual_types=JE_MT, quiet=True)
ck('T13 反例：去掉「关联方属性」列 → C3 必须转 ⊘降级（证明降级判定真在看字段、非恒真）',
   _JRna['表'].set_index('测试').loc['C3', '状态'] == rt._JE_DEG)
ck('T13 口径字符串带出合计行剔除说明（剔除必须留痕，不静默丢弃）',
   '已剔除合计/小计行 1 行' in JR['口径'], JR['口径'][-60:])
# 反例：科目表口径切换必须改变 A5 判定
_JA5 = pd.DataFrame([
    _je_row('A1', 'SA', '2023-06-15', '2023-06-15', '6001010000', '主营业务收入',
            50000.0, 0.0),
    _je_row('A1', 'SA', '2023-06-15', '2023-06-15', '1002010000', '银行存款',
            0.0, 50000.0)])
_r07 = rt.je_tests(_JA5, manual_types=JE_MT, params={'acct_scheme': '2007准则'}, quiet=True)
_r01 = rt.je_tests(_JA5, manual_types=JE_MT, params={'acct_scheme': '2001制度'}, quiet=True)
ck('T13 反例：借记 6001 在 2007准则下命中、2001制度下不命中（口径真在切换）',
   _r07['命中行数']['A5'] == 1 and _r01['命中行数']['A5'] == 0,
   f"{_r07['命中行数']['A5']}/{_r01['命中行数']['A5']}")

# ═══ ⑤ je_score ═══
JS = rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=True)
ck('T13 je_score quiet=True 下自检抽样照样计算（补丁⑩：原实现返回空列表）',
   len(JS['自检抽样']) > 0, JS['自检抽样'])
ck('T13 **评分总体不得含合计行键 "||"**（补丁⑫）',
   '||' not in set(JS['凭证评分']['凭证主键']) and '||' not in JS['自检抽样'])
_JMIX = _mk_je(True)
_JMIX.loc[_JMIX['凭证类型'] == 'JA', '凭证类型'] = 'JA'
_JSM = rt.je_score(_JMIX, manual_types=JE_MT, quiet=True)
ck('T13 评分总体 = 手工总体，自动凭证被排除且如实报出两个口径',
   _JSM['评分总体凭证数'] == 7 and _JSM['全表凭证数'] == 28,
   f"{_JSM['评分总体凭证数']}/{_JSM['全表凭证数']}")
_S = JS['凭证评分']
ck('T13 返回的凭证评分表按最终分降序（补丁⑬：否则"优先级"不可用）',
   _S['最终分'].is_monotonic_decreasing, _S['最终分'].head(4).tolist())
ck('T13 未提供 amount_bands → 金额乘数一律 1.0 且明示"大额定性缺失"',
   set(_S['金额乘数'].unique()) == {1.0} and '大额定性缺失' in JS['金额乘数口径'])
_JSb = rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=True,
                   amount_bands={'review': 50000, 'review_src': '测试用',
                                 'pm': 100000, 'pm_src': '测试用',
                                 'om': 500000, 'om_src': '测试用'})
ck('T13 反例：给了 amount_bands → 乘数出现 >1.0（证明乘数真在按金额分档）',
   float(_JSb['凭证评分']['金额乘数'].max()) > 1.0,
   sorted(_JSb['凭证评分']['金额乘数'].unique()))
try:
    rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=True,
                amount_bands={'review': 1, 'pm': 2})
    ck('T13 amount_bands 缺 om 必须抛（三档缺一不可）', False, '缺 om 却放过了')
except ValueError as e:
    ck('T13 amount_bands 缺 om 必须抛（三档缺一不可）', 'om' in str(e))
ck('T13 归一化% 保留两位、无长浮点尾（铁律 5 同类要求）',
   all(len(str(v).split('.')[-1]) <= 2 for v in _S['归一化%']),
   [v for v in _S['归一化%'] if len(str(v).split('.')[-1]) > 2][:3])
ck('T13 五分测试命中 → 强制检查清单非空（U2/U7/T1/C5 各一张）',
   len(JS['强制检查清单']) == 4, len(JS['强制检查清单']))
ck('T13 ✗不可做的测试不计入可得满分（54 = 实跑 18 项权重和）',
   JS['可得满分'] == 54.0 and len(JS['实跑测试']) == 18
   and len(JS['不可做测试']) == 8,
   f"{JS['可得满分']}/{len(JS['实跑测试'])}/{len(JS['不可做测试'])}")
ck('T13 低区分度命中率已算出且 C3 在内（真数据上它命中面极广）',
   isinstance(JS['各测试凭证命中率'], dict) and 'C3' in JS['各测试凭证命中率'])
_ld0 = rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=True,
                   params={'low_disc_rate': 0.0})['低区分度测试']
_ld9 = rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=True,
                   params={'low_disc_rate': 0.99})['低区分度测试']
ck('T13 反例：low_disc_rate 阈值真在起作用（0 → 13 项全列；0.99 → 只剩命中率 100% 的 U1）',
   len(_ld0) == 13 and _ld9 == ['U1'], f'{len(_ld0)}/{_ld9}')
# U1 命中率 100% 是低区分度的教科书案例：无 expected_posters 白名单时改用
ck('T13 U1 命中率 == 100%（无白名单→用“低频过账人”代理，小样本下人人低频→零区分度）',
   JS['各测试凭证命中率']['U1'] == 1.0, JS['各测试凭证命中率']['U1'])
# 掩码：（空）占位符必须原样保留。掩码作用在函数内部的显示表 show 上、不随返回值出来，
# 所以只能截 stdout 验（上一版误检返回表的列名，是恒真断言）。
import contextlib as _clm
_bm = io.StringIO()
with _clm.redirect_stdout(_bm):
    # top=7：U7 那张凭证（15001000002，12 分）排第 6，top=5 截不到它，
    # 也就验不到「（空）」是否被掩码毁掉（上一版即因此假失败）
    rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=False, mask_names=True, top=7)
_mout = _bm.getvalue()
ck('T13 mask_names=True 不得毁掉 U7 的证据本体（（空）须原样保留，补丁⑭）',
   '（**' not in _mout and '（空）' in _mout,
   [l for l in _mout.splitlines() if '（**' in l][:2])
_bu = io.StringIO()
with _clm.redirect_stdout(_bu):
    rt.je_score(JE, res=JR, manual_types=JE_MT, quiet=False, mask_names=False, top=5)
_uout = _bu.getvalue()
ck('T13 反例：mask_names=False 时真实姓名 U09 必须出现（证明掩码真在起作用、上一条非恒真）',
   'U09' in _uout, [l for l in _uout.splitlines() if 'U09' in l][:1])
ck('T13 反例：mask_names=True 时 U09 必须被掩掉', 'U09' not in _mout)

# ═══ ⑥ _je_fmt：显示层（补丁⑥⑦的回归）═══
_JF = rt._je_fmt(pd.DataFrame({
    '命中金额': [7578620.919999999, 6296520901.51], '占比%': [0.2, 31.15],
    '凭证编号': ['600000004', '800000035'], '说明': ['很长的一段说明' * 30, '短']}),
    money=['命中金额', '占比%'], width=20)
ck('T13 _je_fmt 金额千分位 + 两位小数（铁律 5）',
   _JF['命中金额'].tolist() == ['7,578,620.92', '6,296,520,901.51'], _JF['命中金额'].tolist())
ck('T13 _je_fmt 百分比也补齐两位（0.2 → 0.20）', _JF['占比%'].tolist() == ['0.20', '31.15'])
ck('T13 _je_fmt 不改动编号列（不得变成 600,000,004.00）',
   _JF['凭证编号'].tolist() == ['600000004', '800000035'], _JF['凭证编号'].tolist())
ck('T13 _je_fmt 按 width 截断长文本（替代与千分位不兼容的 maxcolwidths）',
   len(_JF['说明'].iloc[0]) == 21 and _JF['说明'].iloc[0].endswith('…')
   and _JF['说明'].iloc[1] == '短')
try:                                     # 回归：这个组合曾抛 ValueError
    _txt = _JF.to_markdown(index=False, disable_numparse=True)
    ck('T13 _je_fmt + disable_numparse 不抛错且无科学计数法',
       'e+' not in _txt.lower() and '7,578,620.92' in _txt)
except ValueError as e:
    ck('T13 _je_fmt + disable_numparse 不抛错且无科学计数法', False, str(e)[:60])
import contextlib as _cl
_buf = io.StringIO()
with _cl.redirect_stdout(_buf):
    rt.je_tests(JE, manual_types=JE_MT, quiet=False)
    rt.je_score(JE, manual_types=JE_MT, quiet=False, top=5)
_out = _buf.getvalue()
ck('T13 je_tests/je_score 全部打印输出无科学计数法（铁律 5）',
   'e+' not in _out.lower(), [l for l in _out.splitlines() if 'e+' in l.lower()][:2])
ck('T13 打印输出金额带千分位（可读）', ',00' in _out or ',0' in _out)
# 这条断言上一版是**侥幸通过**的：它只找 ' nan '/'nan 倍'/'nan 天'，而本族自己的
# 说明文字里就写着「不记 nan」，措辞一改就可能假失败；反过来，真出现
# '| nan |' 这种表格里的 nan 值它也抓不到。改为按 nan **作为值出现**的形态匹配，
# 并显式排除本族解释“为何不记 nan”的说明行。
import re as _re13
_nan_pat = _re13.compile(r'(=\s*nan\b)|(\|\s*nan\s*\|)|(nan\s*[倍天%元行张])|(\bnan\b\s*[,，。；])')
_nan_hits = [l for l in _out.splitlines()
             if _nan_pat.search(l) and '不记 nan' not in l]
ck('T13 打印输出不得出现 nan 值（缺什么要说缺什么，不塞 nan）', not _nan_hits, _nan_hits[:2])
# 反例：把 nan 真塞进输出，这条断言必须抓到（证明它非恒真）
ck('T13 反例：nan 检测模式对真 nan 值有效（证明上一条非恒真）',
   bool(_nan_pat.search('窗口日均/全期日均 = nan 倍'))
   and bool(_nan_pat.search('| T1 | nan | 5 |'))
   and bool(_nan_pat.search('滞后中位 nan 天')),
   '模式须抓到「= nan 倍」、表格单元格 nan、「nan 天」三种形态')


print('\n' + '=' * 62)
print(f'通过 {len(PASS)} / 失败 {len(FAIL)}')
if FAIL:
    print('失败项:')
    for f in FAIL:
        print('  ✗', f)
    sys.exit(1)
print('全部通过 ✓  —— 每条新检查都有反例证明其非恒真')
