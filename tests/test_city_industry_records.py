"""Fictional government documents, with an independent review double."""
import json
from unittest import TestCase
from unittest.mock import Mock

from report_service.city_facts import review, merge_facts, cross_check
from tests.test_city_facts import document, model, proposal

REGION = ('江苏省', '常州市')
SOURCE = 'https://industry.example.gov.cn/statistics'
CHAIN = '2023年常州市精密陶瓷产业链规上企业达65家，总营业收入达102亿元。'
FIELDS = dict(topic='产业基础', kind='stat', subject='常州市精密陶瓷产业链',
              predicate='总营业收入', value='102亿元', period='2023年', location='常州市')
TITLE = '常州市工业和信息化局关于促进绿色制造的建议答复函'
HEAD = TITLE + '\n现答复如下：\n产业稳步增长。'
FOOT = '\n常州市工业和信息化局\n2024年3月15日'
CLAUSE = '截至2023 年末，全市陶瓷及玻璃规上企业28 家，\n营收32.7 亿元，同比增长5.4%。'
REVENUE = dict(subject='全市陶瓷及玻璃规上企业', predicate='营收', value='32.7 亿元', period='截至2023 年末')
REPORT = '2023年常州市国民经济和社会发展统计公报'
CAPTION = REPORT + '\n信息来源：市统计局\n'
STATS = '电机产量3.8万台，增长6.2%；陶瓷件产量1.5万只，下降2.0%。'
OUTPUT = dict(subject='常州市', predicate='陶瓷件产量', value='1.5万只')


class IndustryRecordsTest(TestCase):
    def assess(self, text=CHAIN, *quotes, ok=False, url=SOURCE, **updates):
        doc = document(text, url=url)
        candidate = proposal(doc, *quotes, **dict(FIELDS, **updates))
        reviewer = Mock(side_effect=model)
        row, = review([candidate], [doc], *REGION, reviewer)
        if ok:
            reviewer.assert_called_once()
            self.assertEqual(row['status'], 'verified', row)
            self.assertNotIn('company', row)
            for ref in row['evidence']:
                self.assertEqual(ref['quote'], text[ref['start']:ref['end']])
        else:
            reviewer.assert_not_called()
            self.assertEqual(row['status'], 'pending', row)
        return row

    def test_named_chain_annual_metrics_bound_to_actual_scope(self):
        self.assess(ok=True)
        self.assess(ok=True, predicate='规上企业', value='65家')
        self.assess(CHAIN.replace('产业链', '产业集群'), subject='常州市精密陶瓷产业集群', ok=True)
        for change in [dict(value='102万元'), dict(period='2024年'), dict(subject='常州市'),
                       dict(subject='常州市精密陶瓷'), dict(predicate='营业收入'),
                       dict(predicate='规上企业'), dict(predicate='总产值'), dict(value='65家'),
                       dict(url='https://abc.gov.cn.example.org/'),
                       dict(url='https://abc.gov.cn@outside.example.org')]:
            self.assess(**change)
        for lead in ['草案。', '假设。', '以下为预测数据。', '截至', '举例。', '可能']:
            self.assess(lead + CHAIN, CHAIN)
        self.assess(CHAIN + '上述数据有误。', CHAIN)
        self.assess(CHAIN + CHAIN, CHAIN)
        self.assess(CHAIN.replace('达102', '超过102'))
        self.assess(CHAIN.replace('总营业收入', '预计总营业收入'))
        self.assess(CHAIN.replace('102亿元', '102亿元以上'))

    def test_local_bureau_issuer_cannot_be_inferred_from_url_or_mention(self):
        text = HEAD + CLAUSE + FOOT
        row = self.assess(text, TITLE, CLAUSE, ok=True, **REVENUE)
        self.assertEqual([x['quote'] for x in row['evidence']], [TITLE, CLAUSE])
        self.assess(text, CLAUSE, subject='常州市', predicate='陶瓷及玻璃规上企业',
                    value='28 家', period='截至2023 年末', ok=True)
        for other in [text.replace('常州市','南通市'), HEAD + CLAUSE, CLAUSE + FOOT,
                      HEAD + '宁波市发布如下数据。' + CLAUSE + FOOT,
                      HEAD + '以下数据为其他地区。' + CLAUSE + FOOT,
                      text.replace(FOOT, FOOT.replace('常州市','南通市')),
                      HEAD + CLAUSE + '上述数据已撤回。' + FOOT]:
            self.assess(other, CLAUSE, **REVENUE)
        for change in [dict(period='2023年'), dict(subject='全市陶瓷规上企业'),
                       dict(subject='常州市'), dict(value='5.4%'), dict(value='28家')]:
            self.assess(text, CLAUSE, **dict(REVENUE, **change))

    def test_report_needs_complete_scope_and_single_original_title(self):
        text = CAPTION + '全年工业增加值12亿元。' + STATS
        self.assess(text, REPORT, STATS, ok=True, **OUTPUT)
        for other in [text.replace('市统计局', '市档案馆'), text.replace('全年工业', '上半年工业'),
                      CAPTION + STATS, text.replace('全年工业', '去年全年工业'),
                      text.replace('全年工业','外县全年工业'), CAPTION + text,
                      text.replace('全年工业','预计全年工业')]:
            self.assess(other, REPORT, STATS, **OUTPUT)
        self.assess(text, REPORT, STATS.split('；')[1], **OUTPUT)
        self.assess(text, REPORT, STATS, **dict(OUTPUT, value='3.8万台'))
        self.assess(text, REPORT, STATS, **dict(OUTPUT, value='2.0%'))
        self.assess(text, REPORT, STATS, **dict(OUTPUT, period='2022年'))

    def test_adjacent_warnings_period_switches_and_ambiguous_figures(self):
        for before in ('以下数据未经核实。', '此为规划。', '以下数字均属拟定值。', '以下数字没有事实依据。'):
            self.assess(before + CHAIN, CHAIN)
        for after in ('本统计仅系举例。', '上述数据并非实际数据。', CHAIN.replace('102', '99')):
            self.assess(CHAIN + after, CHAIN)
        self.assess(CHAIN.replace('102', '10\f2'))
        primary = self.assess(CHAIN + '另有产品排名全国前三。', CHAIN, ok=True)
        total = self.assess(CHAIN.replace('规上', ''), ok=True)
        self.assertEqual({r['industry_scope'] for r in merge_facts([primary, total])}, {'企业', '规上企业'})
        self.assess(CHAIN.replace('2023', '2022') + CHAIN, CHAIN, ok=True)
        for before in ('本段为2022年基期数据。', '参考以下南京市数据。', '下列数据尚未经核实。',
                       '三、未来三年规划目标', '2022年无锡市统计公报'):
            self.assess(CAPTION + before + '\n全年工业增加值12亿元。' + STATS, REPORT, STATS, **OUTPUT)
        text = CAPTION + '全年工业增加值12亿元。'
        for after in ('以上数据不代表实际产量。', '陶瓷件产量2.3万只。'):
            self.assess(text + STATS + after, REPORT, STATS, **OUTPUT)
        for lead in ('该段为上年数据。', '某重点企业数据如下。', '二〇二二年回顾。', '以下为设计值。'):
            self.assess(text + lead + STATS, REPORT, STATS, **OUTPUT)
        self.assess('草稿\n' + text + STATS, REPORT, STATS, **OUTPUT)
        self.assess(TITLE + '\n您提及南通市的情况，现答复如下：\n该地产业增长。' + CLAUSE + FOOT,
                    CLAUSE, **REVENUE)
        self.assess(TITLE + '\n您在建议中提及以下数据。' + CLAUSE + '现答复如下：另行统计。' + FOOT,
                    CLAUSE, **REVENUE)

    def test_review_can_veto_and_comparison_never_mixes_issuers(self):
        doc = document(CHAIN, url=SOURCE)
        def veto(system, payload):
            item, = json.loads(payload)['facts']
            return json.dumps({'reviews':[{'id':item['id'], 'verdict':'pending'}]})
        checked, = review([proposal(doc, **FIELDS)], [doc], *REGION, veto)
        self.assertEqual(checked['status'], 'pending')
        old = self.assess(ok=True)
        new = self.assess(CHAIN.replace('102', '115'), value='115亿元', ok=True)
        self.assertEqual([x['status'] for x in merge_facts([old, new])], ['conflict', 'conflict'])

    def test_capacity_units_and_conflicting_documents(self):
        from tests.test_city_table_records import BODY, ISSUER
        def assess(text, value, period='2023年'):
            doc = document(text)
            r = proposal(doc, **dict(FIELDS, subject='常州薄膜工厂', predicate='设计产能',
                                     period=period, value=value))
            row, = review([r], [doc], *REGION, model)
            self.assertEqual(row['status'], 'verified')
            return row
        a = assess(BODY.replace('万片', '万支'), '10,000 万支')
        b = assess(BODY.replace('万片', '万支').replace('10,000', '12,000'), '12,000 万支', '2023 年')
        c = assess(BODY.replace('万片', '万支').replace(ISSUER, '清溪有限公司'), '10,000 万支')
        self.assertEqual([x['status'] for x in merge_facts([a,b,c])], ['conflict','conflict','verified'])

    def test_explicit_denials_in_another_batch(self):
        from tests.test_city_filing_records import (HEADER, IDENTITY, ISSUER, CHANGE, CHANGE_FIELDS,
                                                   CERT_FIELDS, SIGN, SIGN_FIELDS)
        for sentence, fields, denial in [
            (SIGN, SIGN_FIELDS, '未签署《配套协议》'),
            (CHANGE, CERT_FIELDS, '尚未完成远山机电的直接供应商认证'),
            (CHANGE, CHANGE_FIELDS, '的直接客户未由北岸机械变更为远山机电')
        ]:
            src = document(HEADER + IDENTITY + '\f' + sentence)
            claim = proposal(src, IDENTITY, sentence, topic='存量企业', kind='event',
                             subject=ISSUER, location='常州', **fields)
            row, = review([claim], [src], *REGION, model)
            self.assertEqual(row['status'], 'verified')
            refutation = fields['period'] + '，' + ISSUER + denial + '。'
            result, = cross_check([row], [src, document(refutation)])
            self.assertEqual(result['status'], 'conflict')
            self.assertEqual(result['evidence'][-1]['quote'], refutation)
            reverse = ISSUER + '于' + fields['period'].removesuffix('起') + denial + '。'
            result, = cross_check([row], [src, document(reverse)])
            self.assertEqual(result['status'], 'conflict')
            other, = cross_check([row], [src, document(refutation.replace(ISSUER, '常州光明有限公司'))])
            self.assertEqual(other['status'], 'verified')
