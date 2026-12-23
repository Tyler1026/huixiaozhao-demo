import hashlib
import unittest
from datetime import date

from backend.public_directions import direct_project, direction_targets, project_targets, public_reference


YEAR = date.today().year
CITY = '江浦市'
BODY = ('依托现有园区，打造智能传感专业\n      — 3 —\f园区，'
        '引进压力传感器、柔性电极等企业，推进本地配套。')
PROJECT = ('推动产业升级。大力发展生物医药、智能装备等产业，'
           '加快星桥精密测量、双林动力等项目建设，扩大合作。')


def source(text, quote):
    return dict(source_type='government', url='https://example.gov.cn/a', quote=quote,
                _fulltext=text, fulltext_sha256=hashlib.sha256(text.encode()).hexdigest())


def reply(body=BODY, *, quote=None, heading='二、下一步工作举措', issuer='江浦市科技局', year=YEAR):
    text = (f'{issuer}关于市人大第十二号建议\n答复意见的函\n'
            '感谢您的建议，现答复如下：\n一、现状\n经研究。\n'
            f'{heading}\n{body}\n{issuer}\n{year}年1月1日')
    return source(text, quote or body)


def report(body=PROJECT, *, heading=f'三、{YEAR}年重点工作', year=YEAR):
    text = (f'{year}年江浦市政府工作报告（全文）\n发布时间：{year}-01-01\n政府工作报告\n'
            f'{year}年1月1日在江浦市第九届人民代表大会第五次会议上\n'
            '各位代表：现在，我代表市人民政府，向大会报告工作，请予审议。\n'
            '一、回顾\n审议了本市的产业法规草案。\n'
            f'{heading}\n（二）推进产业优化\n{body}')
    return source(text, body)


class PublicDirectionsTests(unittest.TestCase):
    def test_reply_has_its_own_scope_and_evidence(self):
        row = reply()
        self.assertEqual(direction_targets(row, '江浦'), ['压力传感器', '柔性电极'])
        self.assertEqual(project_targets(row, CITY), ['智能传感专业园区'])
        ref = public_reference(row, CITY, '压力传感器', purpose='public_direction')
        self.assertEqual(ref['kind'], 'official_reply')
        self.assertEqual(ref['issuer'], '江浦市科技局')
        self.assertEqual(ref['match']['quote'], '引进压力传感器、柔性电极等企业')
        park = public_reference(row, CITY, '智能传感专业园区', purpose='project_followup')
        self.assertIn('— 3 —\f', park['match']['quote'])
        for entry in (ref, park):
            for field in ('context', 'match', 'section'):
                span = entry[field]
                self.assertEqual(row['_fulltext'][span['start']:span['end']], span['quote'])
        for purpose in ('planned_development', 'project_followup', 'constraint'):
            self.assertIsNone(public_reference(row, CITY, '压力传感器', purpose=purpose))

    def test_report_requires_exact_name_and_original_action(self):
        row = report()
        self.assertEqual(project_targets(row, CITY), ['星桥精密测量', '双林动力'])
        ref = public_reference(row, CITY, '双林动力', purpose='project_followup')
        self.assertEqual(ref['kind'], 'government_work_report')
        self.assertEqual(ref['match']['quote'], '加快星桥精密测量、双林动力等项目建设')
        for phrase in ('精密测量', '双林', '生物医药', ref['match']['quote'], PROJECT):
            self.assertIsNone(public_reference(row, CITY, phrase, purpose='project_followup'))
        self.assertEqual(direction_targets(row, CITY), [])

    def test_pdf_soft_break_is_reversible_without_joining_paragraphs(self):
        row = reply('引进压电薄膜传感\n器、柔性微电极等企业。')
        self.assertFalse(direction_targets(row, CITY))
        row['url'] = 'https://example.gov.cn/notice.PDF?download=1'
        ref = public_reference(row, CITY, '压电薄膜传感器', purpose='public_direction')
        match = ref['match']
        self.assertIn('传感\n器', match['quote'])
        self.assertEqual(row['_fulltext'][match['start']:match['end']], match['quote'])
        for text in ('引进\n压力仪表企业。', '引进压力仪表\n\n企业。'):
            self.assertFalse(direction_targets(dict(reply(text), url=row['url']), CITY))

    def test_only_available_original_spans_can_support_the_report(self):
        row = report()
        text = row['_fulltext']
        event = text.index('在江浦市')
        row['_excluded_ranges'] = [(event, event+6)]
        # The dated publication, report title and speech are independent.
        self.assertIn('双林动力', project_targets(row, CITY))
        for marker in ('发布时间', '我代表', '重点工作', '产业优化', '双林动力'):
            offset = text.index(marker)
            self.assertFalse(project_targets(dict(row, excludedRanges=[[offset, offset+1]]), CITY))
        no_publication = text.replace('发布时间', '其他时间')
        row = source(no_publication, PROJECT)
        self.assertIn('双林动力', project_targets(row, CITY))
        self.assertFalse(project_targets(dict(row, _excluded_ranges=[[event, event+6]]), CITY))

    def test_no_authority_from_metadata_only_or_other_cities(self):
        row = report()
        title = row['_fulltext'].splitlines()[0]
        for invalid in (
            dict(source(PROJECT, PROJECT), title=title),
            dict(row, source_type='news'), dict(row, url='https://example.gov.cn.test/a'),
            dict(row, url='https://example.gov.cn@test.gov.cn/'), dict(row, fulltext_sha256='x'),
            source(row['_fulltext'].replace('在江浦市', '在江州市'), PROJECT),
            source(row['_fulltext'].replace('我代表市人民政府', '我代表某企业'), PROJECT),
            report(heading=f'三、{YEAR}年江州市重点工作'), report(heading=f'二、{YEAR}年工作回顾'),
            report(year=YEAR-1), report('江州市建设情况：' + PROJECT),
            report('江州市公布另一个方案。' + PROJECT),
        ):
            with self.subTest(row=invalid):
                self.assertEqual(project_targets(invalid, CITY), [])
        self.assertEqual(project_targets(row, '江州市'), [])

    def test_exclusions_and_source_offsets_apply_to_all_support(self):
        row = reply()
        text = row['_fulltext']
        for hit in ('关于', '答复如下', '下一步', '压力传感器', '科技局\n', '年1月1'):
            offset = text.index(hit)
            self.assertFalse(direction_targets(dict(row, _excluded_ranges=[(offset, offset+1)]), CITY))
        for ranges in (None, [0, 10], [[1, 0]], [[1, len(text)+1]], [['1', 5]]):
            self.assertFalse(direction_targets(dict(row, _excluded_ranges=ranges), CITY))
        self.assertFalse(direction_targets(source(text + BODY, BODY), CITY))
        self.assertFalse(direction_targets(dict(row, quote=BODY.replace('压力', '温度')), CITY))
        self.assertEqual(direction_targets(dict(row, _excluded_ranges=[(text.index('现状'), text.index('现状')+1)]),
                                           CITY), ['压力传感器', '柔性电极'])

    def test_letter_speaker_heading_signature_and_time_must_agree(self):
        text = reply()['_fulltext']
        for invalid in (
                reply(issuer='江州市科技局'), reply(heading='一、代表建议'), reply(year=YEAR-1),
                source(text.replace('现答复如下', '您的建议如下'), BODY),
                source(text.replace('江浦市科技局\n', '江州市科技局\n'), BODY),
                source(text.split(BODY)[0]+BODY, BODY),
                source(text+'\n已失效', BODY), source(text+f'\n有效期至{YEAR-1}年12月31日', BODY),
                source(text.replace(BODY, '附件：来信原文\n'+BODY), BODY),
                source(text.replace(BODY, BODY+'\n三、其他城市工作\n'+BODY), BODY),
        ):
            self.assertFalse(direction_targets(invalid, CITY))

    def test_clipped_letters_denials_and_elsewhere(self):
        quote = '引进柔性电极企业'
        for statement in ('禁止{}。', '未采纳以下内容，{}。', '外地园区，{}。', '江州市计划，{}。',
                          '您提出的建议：{}。', '建议原文：“{}”。', '过去曾经{}。', '{}，现已取消。',
                          '{}。上述建议未获采纳。', '外省案例，{}。', '{}。\n三、其他事项\n{}。'):
            with self.subTest(statement=statement):
                self.assertEqual(direction_targets(reply(statement.format(quote, quote), quote=quote), CITY), [])
        for statement in ('引进优质企业。', '招引一批重大项目。', '引进上游材料。重点支持柔性电极企业。',
                          '引进\n\n柔性电极企业。', '引进\n  柔性电极企业。', '引进压力传感器。柔性电极企业。',
                          '引进\n柔性电极企业。其他内容。\n— 3 —\f', '引进柔性电极项目。'):
            self.assertFalse(direction_targets(reply(statement), CITY))

    def test_no_table_unrelated_listing_or_loose_project_phrase(self):
        for text in ('在建产能表，推进元件生产项目。', '推进元件生产项目\t年产值',
                     '加快重大项目建设。', '考察项目建设。', '双林动力项目建设。', '研究双林动力项目建设。',
                     '外市，启动智能装备基地。', '提案内容：建设双林动力基地。'):
            with self.subTest(statement=text):
                self.assertFalse(project_targets(report(text), CITY))

    def test_direct_project_is_a_local_action_not_a_claim_of_progress(self):
        focus = '压力仪表中试平台'
        quote = f'{CITY}正在推进{focus}建设，服务需求另行核实。'
        self.assertTrue(direct_project(source(quote, quote), '江浦', focus))
        for stage in ('已正式投产', '仍在规划，尚未投产'):
            text = '东桥区储能装备项目' + stage + '，具体采购需求须另行核实。'
            self.assertTrue(direct_project(source(text, text), '东桥区', '储能装备项目'))
        self.assertFalse(direct_project(source(quote, quote), CITY, '中试平台'))
        self.assertFalse(direct_project(source(quote, quote), CITY, '正在推进' + focus))

    def test_a_failed_public_reference_cannot_use_the_direct_path(self):
        focus = '压力仪表中试平台'
        quote = f'{CITY}正在推进{focus}建设。'
        row = source(quote, quote)
        for invalid in (reply(quote, year=YEAR-1), report(quote, heading='三、往年工作回顾'),
                        dict(row, _excluded_ranges=[[1, 3]]), dict(row, city_record='industry'),
                        source('来信建议：\n' + quote, quote), source('代表建议：' + quote, quote),
                        source('代表建议：\n' + quote, quote), source(quote+'上述说法不属实。', quote),
                        source('江州市否认以下说法：' + quote, quote)):
            self.assertFalse(direct_project(invalid, CITY, focus))
        for statement in ('江浦市代表建议建设{}。', '江浦市不建设{}。', '江浦市建设{}，后因资金问题取消。',
                          '江浦市赴江州市考察，推进{}建设。', '江浦市拟建设装备项目，另提及{}。',
                          '江浦市产业情况良好。江州市推进{}建设。', '项目清单 | 江浦市建设{}。'):
            text = statement.format(focus)
            with self.subTest(text=text):
                self.assertFalse(direct_project(source(text, text), CITY, focus))


if __name__ == '__main__':
    unittest.main()
