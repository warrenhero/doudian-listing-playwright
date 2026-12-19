#!/usr/bin/env python3
"""Synthetic tests for base_writeback. update is injected; no Lark access."""
import contextlib, importlib.util, io, json, unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bw = _load('base_writeback')
ALLOWED = {'草稿状态', '草稿ID', '字段差异摘要', '耗时秒', '阻塞原因'}


def prod(state='未开始', draft_id=None):
    return {'record_id': 'p1', '草稿状态': [state] if state else None, '草稿ID': draft_id}


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, rid, fields):
        self.calls.append((rid, dict(fields)))


class Tests(unittest.TestCase):
    def refused(self, p):
        rec = Recorder()
        with self.assertRaises(bw.AlreadyFilled) as cm:
            bw.begin_fill(p, rec)
        self.assertEqual(rec.calls, [])
        return str(cm.exception)

    def test_begin_refused_when_draft_id_present(self):
        self.refused(prod('未开始', 'D123'))

    def test_begin_refused_when_saved(self):
        self.refused(prod('草稿已保存'))

    def test_begin_refused_when_unknown(self):
        self.assertIn('只读恢复', self.refused(prod('未知')))

    def test_begin_refused_when_filling(self):
        self.refused(prod('填充中'))

    def test_begin_allowed_when_blocked_or_not_started(self):
        for s in ('阻塞', '未开始', None):
            rec = Recorder()
            bw.begin_fill(prod(s), rec)
            self.assertEqual(rec.calls, [('p1', {'草稿状态': '填充中'})])

    def test_begin_update_allows_existing_draft(self):
        for s in ('草稿已保存', '阻塞', '未开始'):
            rec = Recorder()
            bw.begin_update(prod(s, 'D123'), rec)
            self.assertEqual(rec.calls, [('p1', {'草稿状态': '填充中'})])

    def test_begin_update_still_refuses_unknown_and_filling(self):
        for s in ('未知', '填充中'):
            rec = Recorder()
            with self.assertRaises(bw.AlreadyFilled):
                bw.begin_update(prod(s, 'D123'), rec)
            self.assertEqual(rec.calls, [])

    def test_finish_writes_id_and_state(self):
        rec = Recorder()
        bw.finish_saved('p1', 'D9', '无差异', 12.5, rec)
        self.assertEqual(rec.calls, [('p1', {'草稿状态': '草稿已保存', '草稿ID': 'D9', '字段差异摘要': '无差异', '耗时秒': 12.5})])

    def test_blocked_draft_with_id_can_be_refilled(self):
        # 上一轮保存了草稿但有未闭合项（阻塞）：批量重扫时应能在同一草稿上继续，而不是被「已有草稿ID」挡住
        rec = Recorder()
        bw.begin_fill(prod('阻塞', 'D1'), rec)
        self.assertEqual(rec.calls, [('p1', {'草稿状态': '填充中'})])

    def test_finish_result_saved_only_when_clean(self):
        rec = Recorder()
        bw.finish_result('p1', 'D9', '无差异', 3.0, [], rec)
        self.assertEqual(rec.calls, [('p1', {'草稿状态': '草稿已保存', '草稿ID': 'D9', '字段差异摘要': '无差异', '耗时秒': 3.0})])

    def test_finish_result_blocks_on_failed_field(self):
        rec = Recorder()
        bw.finish_result('p1', 'D9', '无差异', 3.0, [{'field': '颜色分类', 'error': '级联失败'}], rec)
        (rid, fields), = rec.calls
        self.assertEqual(fields['草稿状态'], '阻塞')
        self.assertEqual(fields['草稿ID'], 'D9')
        self.assertIn('颜色分类', fields['阻塞原因'])

    def test_finish_result_blocks_on_diff(self):
        rec = Recorder()
        bw.finish_result('p1', 'D9', '规格顺序', 3.0, [], rec)
        (rid, fields), = rec.calls
        self.assertEqual(fields['草稿状态'], '阻塞')
        self.assertIn('规格顺序', fields['阻塞原因'])

    def test_missing_draft_id_never_clears_existing_id(self):
        for failed, summary in (([], '无差异'), ([{'field': '颜色分类', 'error': 'x'}], '无差异'), ([], '规格顺序')):
            rec = Recorder()
            bw.finish_result('p1', None, summary, 3.0, failed, rec)
            self.assertNotIn('草稿ID', rec.calls[0][1], (failed, summary))
        rec = Recorder()
        bw.finish_saved('p1', None, '无差异', 1.0, rec)
        self.assertNotIn('草稿ID', rec.calls[0][1])

    def test_blocked_and_unknown(self):
        rec = Recorder()
        bw.mark_blocked('p1', '类目缺失', rec)
        bw.mark_unknown('p1', rec)
        self.assertEqual(rec.calls, [('p1', {'草稿状态': '阻塞', '阻塞原因': '类目缺失'}), ('p1', {'草稿状态': '未知'})])

    def test_only_allowed_fields_written(self):
        rec = Recorder()
        bw.begin_fill(prod(), rec)
        bw.finish_saved('p1', 'D', 's', 1, rec)
        bw.mark_blocked('p1', 'r', rec)
        bw.mark_unknown('p1', rec)
        keys = set().union(*(set(f) for _, f in rec.calls))
        self.assertTrue(keys <= ALLOWED, keys)


class CliTests(unittest.TestCase):
    def _run(self, argv, rows=(), calls=None, update=None):
        calls = calls if calls is not None else []
        if update is None:
            update = lambda rid, fields: calls.append((rid, dict(fields)))  # noqa: E731
        rd = lambda base, table, flt=None: list(rows)  # noqa: E731
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bw.main(argv, read_rows=rd, update=update)
        text = out.getvalue().strip()
        return code, (json.loads(text) if text else None), err.getvalue(), calls

    def test_begin_reads_product_and_writes_filling(self):
        code, out, err, calls = self._run(
            ['begin', '--base-token', 'tok', '--product', 'p1'], rows=[prod()])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [('p1', {'草稿状态': '填充中'})])
        self.assertEqual(out['action'], 'begin_fill')
        self.assertEqual(out['written'][0]['fields'], {'草稿状态': '填充中'})

    def test_begin_saved_product_refused_unless_update_flag(self):
        p = dict(prod('草稿已保存'), 草稿ID='D1')
        argv = ['begin', '--base-token', 'tok', '--product', 'p1']
        code, _, err, calls = self._run(argv, rows=[p])
        self.assertEqual((code, calls), (1, []))
        self.assertIn('AlreadyFilled', err)
        code, out, err, calls = self._run(argv + ['--update'], rows=[p])
        self.assertEqual(code, 0, err)
        self.assertEqual(out['action'], 'begin_update')
        self.assertEqual(calls, [('p1', {'草稿状态': '填充中'})])

    def test_begin_refuses_unknown_state_and_missing_product(self):
        code, _, err, calls = self._run(
            ['begin', '--base-token', 'tok', '--product', 'p1'], rows=[prod('未知')])
        self.assertEqual((code, calls), (1, []))
        self.assertIn('只读恢复', err)
        code, _, err, calls = self._run(
            ['begin', '--base-token', 'tok', '--product', 'p9'], rows=[prod()])
        self.assertEqual((code, calls), (1, []))
        self.assertIn('p9', err)

    def test_finish_clean_saved_and_failed_json_blocks(self):
        argv = ['finish', '--base-token', 'tok', '--product', 'p1', '--diff-summary', '无差异', '--seconds', '3.5']
        code, out, err, calls = self._run(argv + ['--draft-id', 'D9'], rows=[])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [('p1', {'草稿状态': '草稿已保存', '草稿ID': 'D9',
                                        '字段差异摘要': '无差异', '耗时秒': 3.5})])
        failed = json.dumps([{'field': '颜色分类', 'error': '级联失败'}], ensure_ascii=False)
        code, out, err, calls = self._run(argv + ['--failed', failed], rows=[])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls[0][1]['草稿状态'], '阻塞')
        self.assertIn('颜色分类', calls[0][1]['阻塞原因'])
        self.assertNotIn('草稿ID', calls[0][1])  # 不传 --draft-id 时不清空已有值

    def test_blocked_and_unknown_subcommands(self):
        calls = []
        code, out, err, calls = self._run(
            ['blocked', '--base-token', 'tok', '--product', 'p1', '--reason', '类目缺失'], rows=[], calls=calls)
        self.assertEqual(code, 0, err)
        code, out, err, calls = self._run(
            ['unknown', '--base-token', 'tok', '--product', 'p1'], rows=[], calls=calls)
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [('p1', {'草稿状态': '阻塞', '阻塞原因': '类目缺失'}),
                                 ('p1', {'草稿状态': '未知'})])

    def test_write_update_uses_utf8_and_expected_cli_shape(self):
        proc = mock.Mock(returncode=0, stdout='{"ok": true}', stderr='')
        with mock.patch.object(bw.subprocess, 'run', return_value=proc) as run:
            bw.write_update('tok', '商品资料', 'p1', {'草稿状态': '填充中'})
        argv = run.call_args.args[0]
        self.assertEqual(run.call_args.kwargs.get('encoding'), 'utf-8')
        self.assertEqual(argv[:3], ['lark-cli', 'base', '+record-batch-update'])
        for flag in ('--base-token', 'tok', '--table-id', '商品资料', '--as', 'user', '--format', 'json'):
            self.assertIn(flag, argv)
        body = json.loads(argv[argv.index('--json') + 1])
        self.assertEqual(body, {'update_records': {'p1': {'草稿状态': '填充中'}}})
        proc2 = mock.Mock(returncode=1, stdout='', stderr='boom')
        with mock.patch.object(bw.subprocess, 'run', return_value=proc2):
            with self.assertRaises(bw.base_gateway.BaseError):
                bw.write_update('tok', '商品资料', 'p1', {})


if __name__ == '__main__':
    unittest.main()
