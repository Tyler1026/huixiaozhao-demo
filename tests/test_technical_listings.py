"""Offline detail-page fixtures, independent of any client, firm or direction."""
import hashlib
import json
import unittest
from datetime import date

from backend.technical_listings import technical_listings


TITLE = '薄膜涂布设备传动机构技术改进'
TASK = '（1）研究涂布辊的传动结构，如何提高连续作业时的速度稳定性。'
GOAL = '（1）设计精密张力控制装置并研究动力传递的可靠性。'
DETAIL = f"""{TITLE}_科创中国
科创中国
您所在的位置:
需求库
\ue62b
技术需求
\ue62b
{TITLE}
{TITLE}
发布时间:
2025-04-02
截止日期:2025-06-30
价格
¥20万
地区：
江苏省       常州市       新北区
需求方：
甲乙***公司
行业领域
新能源产业,汽车零部件
需求背景
本项目即薄膜涂布系统的精密张力控制装置的研制。产品可能应用于新能源汽车。
需解决的主要技术难题
{TASK}
期望实现的主要技术目标
{GOAL}
提交联系方式
友情链接
"""
URL = 'https://www.kczg.org.cn/needs/detailThe?type=1&id=12345'
TOPIC = '薄膜涂布设备'


def original(text=DETAIL, **changes):
    row = dict(id=hashlib.sha256(text.encode()).hexdigest(), url=URL, urls=[URL],
               retrieval='fetched', excerpt=text, title=text.splitlines()[0], published='2025-04-02',
               retrieved_at='2025-04-02T07:12:00+00:00', excludedRanges=[[1, 10]], conflictRanges=[])
    row.update(changes)
    return row


def package(*rows):
    return dict(version='city-pack-v1', synthetic=False, city='常州市', province='江苏省',
                stages={'public_originals': {'evidence': list(rows)}})


def lookup(*rows, topic=TOPIC, city='常州', day=date(2025, 5, 1)):
    return technical_listings(package(*rows), city, topic, as_of=day)


class TechnicalListingsTest(unittest.TestCase):
    def test_only_pending_exact_plain_fields_no_identity_or_price(self):
        start = DETAIL.index(TASK)
        row = original(excludedRanges=[[start, start + len(TASK)]])
        before = json.dumps(row)
        item, = lookup(row)
        self.assertEqual(json.dumps(row), before)
        self.assertEqual(item['status'], 'pending_verification')
        self.assertEqual(item['id'], 'kczg-12345')
        self.assertEqual(item['document_id'], row['id'])
        self.assertEqual(item['url'], URL)
        self.assertEqual(item['task'], TASK)
        self.assertEqual(item['region'], '江苏省 常州市 新北区')
        self.assertEqual(item['deadline'], '2025-06-30')
        for key, (a, b) in item['spans'].items():
            self.assertEqual(item[key], ' '.join(DETAIL[a:b].split()))
        self.assertNotRegex(json.dumps(item, ensure_ascii=False), r'甲乙|公司|万|¥|采购|落户|\*')

    def test_specific_project_and_task_required_for_generic_title(self):
        text = DETAIL.replace(TITLE, '各类科技型企业合作')
        item, = lookup(original(text))
        self.assertEqual(item['task'], GOAL)
        a, b = item['spans']['project_anchor']
        self.assertEqual(text[a:b], '本项目即薄膜涂布系统的精密张力控制装置')
        self.assertFalse(lookup(original(text.replace('本项目即', '其他项目为'))))
        self.assertFalse(lookup(original(text.replace(GOAL, TASK))))
        for topic in ('汽车零部件', '新能源汽车', '设备', ''):
            with self.subTest(topic=topic):
                self.assertFalse(lookup(original(), topic=topic))

    def test_reject_search_lookalikes_aliases_and_conflicting_versions(self):
        for url in (URL + '&id=456', URL.replace('type=1', 'type=2'), URL + '#123',
                    URL.replace('org.cn/', 'org.cn.example.com/'), URL.replace('https', 'http')):
            with self.subTest(url=url):
                self.assertFalse(lookup(original(url=url, urls=[url])))
        other = URL.replace('12345', '999')
        self.assertFalse(lookup(original(urls=[URL, other])))
        self.assertFalse(lookup(original(retrieval='search_summary')))
        self.assertFalse(lookup(original(id='0' * 64)))
        self.assertFalse(lookup(original(), original(DETAIL.replace(TASK, GOAL))))

    def test_legacy_exclusions_conflicts_and_synthetic_documents(self):
        row = original()
        del row['conflictRanges']
        self.assertFalse(lookup(row))
        row['excludedRanges'] = []
        self.assertTrue(lookup(row))
        for field in (TITLE, TASK, '常州市', '2025-06-30'):
            start = DETAIL.index(field)
            self.assertFalse(lookup(original(conflictRanges=[[start, start + len(field)]])))
        for changes in (dict(synthetic=True), dict(version='old')):
            self.assertFalse(technical_listings(dict(package(row), **changes), '常州', TOPIC,
                                                as_of='2025-05-01'))

    def test_reject_mixed_or_identifying_content(self):
        for old, new in [('技术需求', '成果展示'), ('需求背景', '背景介绍'),
                         ('甲乙***公司', '甲乙丙有限公司'), ('提交联系方式', '联系方式'),
                         ('友情链接', '已撤销'), ('友情链接', '截止日期:2026-01-01'),
                         (TITLE, '甲乙薄膜涂布设备传动机构'),
                         (TASK, '张先生，请联系测试单位 13900000000 了解技术需求。'),
                         (TASK, '这里为某甲乙设备有限公司介绍现有的产品研发工作。')]:
            with self.subTest(old=old, new=new):
                self.assertFalse(lookup(original(DETAIL.replace(old, new))))
        self.assertFalse(lookup(original(DETAIL + DETAIL)))
        self.assertFalse(lookup(original(title='其他项目_科创中国')))

    def test_bound_to_city_province_and_valid_open_dates(self):
        for old, new in [('江苏省', '浙江省'), ('常州市', '常州市郊'), ('常州市', '苏州市'),
                         ('2025-06-30', '2025-06-31'), ('2025-06-30', '2025-04-01')]:
            self.assertFalse(lookup(original(DETAIL.replace(old, new))))
        self.assertFalse(lookup(original(), city='苏州'))
        self.assertFalse(lookup(original(published='2025-04-03')))
        self.assertFalse(lookup(original(retrieved_at='2025-03-01T08:00:00+00:00')))
        self.assertFalse(lookup(original(), day='2025-04-01'))
        self.assertFalse(lookup(original(), day='2025-07-01'))
        self.assertTrue(lookup(original(), day='2025-04-02'))
        self.assertTrue(lookup(original(), day='2025-06-30'))
