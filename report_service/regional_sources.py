"""Reviewed public links supplement discovery; they never supply source prose."""
import datetime
import re


_CATALOG = {
    # Reviewed against the original disclosure on 2026-12-10. This rating
    # report quotes official city statistics; it is not the statistical bureau.
    '浙江省湖州市': {
        'expires': datetime.date(2027, 6, 30),
        'stages': frozenset({'economy', 'population', 'industry'}),
        'terms': {'economy': '地区生产总值 GDP 固定资产投资 一般公共预算',
                  'population': '常住人口 人口',
                  'industry': '产业 高端 装备 新材料 新能源 汽车'},
        'sources': ({
            'url': 'https://static.sse.com.cn/disclosure/bond/announcement/company/c/new/2026-07-30/241666_20260730_HFPG.pdf',
            'title': '湖州市产业投资发展集团有限公司相关债券2026年跟踪评级报告（中证鹏元）',
        },),
    },
}


def reviewed_sources(place, stage, today=None):
    row = _CATALOG.get(re.sub(r'\s+', '', place))
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    if not row or stage not in row['stages'] or today > row['expires']:
        return []
    return [dict(source, query_terms=row['terms'][stage]) for source in row['sources'][:2]]
