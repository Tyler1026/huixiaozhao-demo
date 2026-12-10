import datetime
import unittest
from report_service.regional_sources import reviewed_sources


class RegionalSourceTests(unittest.TestCase):
    def test_links_are_scoped_expire_and_never_supply_report_prose(self):
        current=datetime.date(2026,12,10)
        sources=reviewed_sources('浙江省湖州市','economy',current)
        self.assertEqual(len(sources),1)
        self.assertEqual(set(sources[0]),{'url','title','query_terms'})
        self.assertEqual(reviewed_sources('江苏省苏州市','economy',current),[])
        self.assertEqual(reviewed_sources('浙江省湖州市','policy',current),[])
        self.assertEqual(reviewed_sources('浙江省湖州市','enterprises_1',current),[])
        self.assertEqual(reviewed_sources('浙江省湖州市','economy',datetime.date(2027,7,1)),[])
        sources[0]['url']='https://changed.example'
        self.assertNotEqual(reviewed_sources('浙江省湖州市','economy',current)[0]['url'],sources[0]['url'])
