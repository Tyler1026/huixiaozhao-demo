"""Review-only observations never change history through verification saves."""
import copy
import json
from pathlib import Path
import unittest

from backend.auth import AuthError
from backend.kb_edits import save_edit
from backend.verification_comparison import comparison_issue
from tests.test_kb_edits import state, body, PRINCIPAL, KEY

CASES = json.loads(Path(__file__).with_name('verification_comparison_cases.json').read_text(encoding='utf-8'))


def comparison(case):
    return {k: case[k] for k in ('name', 'fileVal', 'kbVal')} | {'raw': case.get('verdict', '不一致')}


class VerificationComparisonTests(unittest.TestCase):
    def test_observation_cases_and_write_guard(self):
        for case in CASES:
            with self.subTest(case=case['label']):
                comp = comparison(case)
                self.assertEqual(not comparison_issue(comp), case['allowed'])
                current = state()
                current['PROJECTS'][KEY]['kb'][0]['known'][0] = comp['kbVal']
                original = copy.deepcopy(current)
                request = body(current, verificationComparison=comp, text=comp['name'] + '：' + comp['fileVal'])
                if case['allowed']:
                    saved = save_edit(request, current, PRINCIPAL, now_ms=1000)
                    self.assertEqual(saved['record']['text'], request['text'])
                    self.assertEqual(current['PROJECTS'], original['PROJECTS'])
                else:
                    with self.assertRaises(AuthError) as caught:
                        save_edit(request, current, PRINCIPAL, now_ms=1000)
                    self.assertEqual(caught.exception.code, 'comparison_not_comparable')
                    self.assertEqual(current, original)

    def test_comparison_must_match_exact_original_and_replacement(self):
        comp = comparison(CASES[0])
        for kind in ('wrong quote', 'other text', 'hidden year', 'empty comparison'):
            with self.subTest(kind=kind):
                current = state()
                current['PROJECTS'][KEY]['kb'][0]['known'][0] = comp['kbVal']
                request = body(current, verificationComparison=copy.deepcopy(comp), text=comp['name'] + '：' + comp['fileVal'])
                if kind == 'wrong quote':
                    request['verificationComparison']['kbVal'] = '2024年南京市100亿元'
                elif kind == 'other text':
                    request['text'] += '模型额外修改了原记录'
                elif kind == 'hidden year':
                    current['PROJECTS'][KEY]['kb'][0]['known'][0] = '2023年地区生产总值26727.0亿元'
                    request = body(current, verificationComparison=dict(comp, kbVal='地区生产总值26727.0亿元'), text='2023年' + comp['name'] + '：' + comp['fileVal'])
                else:
                    request['verificationComparison'] = None
                original = copy.deepcopy(current)
                with self.assertRaises(AuthError):
                    save_edit(request, current, PRINCIPAL, now_ms=1000)
                self.assertEqual(current, original)

    def test_explicit_manual_correction_remains_available(self):
        current = state()
        saved = save_edit(body(current, text='人工核验后的原文修订'), current, PRINCIPAL, now_ms=1000)
        self.assertEqual(saved['record']['text'], '人工核验后的原文修订')


if __name__ == '__main__':
    unittest.main()
