import json
import datetime
import pickle
import unittest
from unittest.mock import patch
from report_service.providers import OpenAIResearchProvider, ProviderError
from report_service.openai_auxiliary import OpenAIAuxiliarySearch
from report_service.openai_auxiliary import _government_url, _OriginalText


class OpenAIAuxiliaryTests(unittest.TestCase):
    def test_cited_relevant_original_is_not_discarded_by_uncited_government_results(self):
        cited='https://news.example/huzhou-economic-release'
        def request(req,**kwargs):
            return 200,json.dumps({'status':'completed','output':[
                {'type':'web_search_call','status':'completed','action':{'sources':[
                    {'url':f'https://statistics.gov.cn/definition-{i}'} for i in range(8)]}},
                {'type':'message','content':[{'annotations':[{'type':'url_citation','url':cited}]}]}
            ]}).encode(),req.full_url
        result=OpenAIAuxiliarySearch('test-key','test-model').discover('湖州市 GDP 总量',request,max_sources=2)
        self.assertEqual(result,[cited,'https://statistics.gov.cn/definition-0'])

    def test_completed_search_sources_survive_incomplete_generated_summary(self):
        def request(req,**kwargs):
            return 200,json.dumps({'status':'incomplete','output':[{'type':'web_search_call',
                'status':'completed','action':{'sources':[{'url':'https://www.gov.cn/a'}]}}]}).encode(),req.full_url
        self.assertEqual(OpenAIAuxiliarySearch('test-key','test-model').discover('公开主题',request),
                         ['https://www.gov.cn/a'])

    def test_discovery_only_accepts_citations_not_generated_text(self):
        seen=[]
        def request(req,**kwargs):
            seen.append(json.loads(req.data))
            return 200,json.dumps({'status':'completed','output':[
                {'type':'message','content':[{'text':'invented prose https://evil.example',
                 'annotations':[{'type':'url_citation','url':'https://www.gov.cn/a'},
                                {'type':'url_citation','url':'http://127.0.0.1/a'}]}]}]}).encode(),req.full_url
        self.assertEqual(OpenAIAuxiliarySearch('test-key','test-model').discover('公开城市主题',request),
                         ['https://www.gov.cn/a'])
        self.assertFalse(seen[0]['store'])
        self.assertEqual(seen[0]['tools'][0]['type'],'web_search')

    def provider(self):
        return OpenAIResearchProvider.from_env({'HXZ_MODEL_URL':'https://api.deepseek.com/v1/chat/completions',
            'HXZ_MODEL_KEY':'primary-key','HXZ_SEARCH_PROVIDER':'exa','HXZ_SEARCH_KEY':'search-key',
            'OPENAI_API_KEY':'aux-key','HXZ_OPENAI_AUX_ENABLED':'1','HXZ_OPENAI_AUX_MODEL':'test-model'})

    def test_original_fetch_and_one_auxiliary_call_preserve_primary(self):
        provider=pickle.loads(pickle.dumps(self.provider()))
        with patch.object(provider,'_primary_search',return_value={'results':[{'url':'https://www.gov.cn/old','text':'original'}]}), \
             patch.object(provider._auxiliary,'discover',return_value=['https://www.gov.cn/new']) as discover, \
             patch.object(provider,'_post_search_json',return_value=(200,json.dumps({'results':[
                 {'url':'https://www.gov.cn/new','text':'separately fetched original'},
                 {'url':'https://www.gov.cn/fake','text':'unrequested'}]}).encode(),None)):
            result=provider._search('公开产业主题',3)
            provider._search('第二个主题',3)
        self.assertEqual(discover.call_count,1)
        self.assertEqual(len(result['results']),2)
        self.assertEqual(provider.api_key,'primary-key')

    def test_auxiliary_failure_does_not_change_primary_results(self):
        provider=self.provider();primary={'results':[{'url':'https://www.gov.cn/old'}]}
        with patch.object(provider,'_primary_search',return_value=primary), \
             patch.object(provider._auxiliary,'discover',side_effect=RuntimeError('aux-key')):
            self.assertEqual(provider._search('公开主题',3),primary)

    def test_disabled_by_default(self):
        provider=OpenAIResearchProvider.from_env({})
        self.assertFalse(hasattr(provider,'_auxiliary'))

    def test_openai_first_search_does_not_share_the_auxiliary_cooldown(self):
        provider = self.provider()
        provider._openai_search_first = True
        source = {'url': 'https://www.gov.cn/a', 'text': 'verified original'}
        with patch.object(provider._auxiliary, 'discover', return_value=[source['url']]) as discover, \
             patch('backend.public_originals.fetch_public_originals', return_value=[source]), \
             patch.object(provider, '_primary_search', side_effect=ProviderError('upstream search HTTP 402')) as exa:
            self.assertEqual(provider._search('first topic', 1), {'results': [source]})
            exa.assert_not_called()
            self.assertEqual(provider._search('second topic', 2), {'results': [source]})
            self.assertEqual(discover.call_count, 2)
            exa.assert_not_called()

    def test_openai_primary_never_falls_back_to_unfunded_search_for_empty_or_sparse_originals(self):
        for rows in ([], [{'url':'https://company.example/a','text':'company original'}]):
            provider=self.provider();provider._openai_search_first=True
            with patch.object(provider._auxiliary,'discover',return_value=['https://company.example/a']), \
                 patch('backend.public_originals.fetch_public_originals',return_value=rows), \
                 patch.object(provider,'_primary_search',side_effect=AssertionError('Exa must not be used')) as exa:
                self.assertEqual(provider._search('全国 企业官网 产品 供应商',8),{'results':rows})
                exa.assert_not_called()

    def test_openai_primary_failure_propagates_without_legacy_search_or_fake_evidence(self):
        provider=self.provider();provider._openai_search_first=True
        with patch.object(provider._auxiliary,'discover',side_effect=ProviderError('upstream search HTTP 429')), \
             patch.object(provider,'_primary_search',side_effect=AssertionError('Exa must not be used')) as exa:
            with self.assertRaises(ProviderError):provider._search('公开主题',5)
            exa.assert_not_called()

    def test_openai_primary_requires_its_own_configuration_instead_of_silently_using_exa(self):
        env={'HXZ_PRIMARY_PROVIDER':'openai','HXZ_ENABLE_LIVE':'1',
             'HXZ_MODEL_URL':'https://model.example/chat/completions','HXZ_MODEL_KEY':'model-key',
             'HXZ_MODEL_NAME':'test-model','HXZ_SEARCH_KEY':'unfunded-exa-key'}
        with self.assertRaises(ValueError):OpenAIResearchProvider.from_env(env)._validate_endpoints()
        env.update(OPENAI_API_KEY='openai-key',HXZ_OPENAI_AUX_ENABLED='1',HXZ_OPENAI_AUX_MODEL='test-model')
        env.pop('HXZ_SEARCH_KEY')
        env.update(HXZ_SEARCH_PROVIDER='unused-legacy',HXZ_SEARCH_URL='not-a-selected-endpoint')
        OpenAIResearchProvider.from_env(env)._validate_endpoints()

    def test_discovery_exposes_safe_http_status_without_returning_generated_or_error_body(self):
        def request(req,**kwargs):return 402,b'PRIVATE RESPONSE BODY',req.full_url
        with self.assertRaisesRegex(ProviderError,'HTTP 402') as caught:
            OpenAIAuxiliarySearch('test-key','test-model').discover('公开主题',request)
        self.assertNotIn('PRIVATE',str(caught.exception))

    def test_company_funnel_uses_selected_openai_path_without_exa_search_or_contents(self):
        from backend.funnel_research import retrieve_companies
        provider=self.provider();provider._openai_search_first=True
        rows=[{'url':'https://company.example/product','text':'separately fetched company original'}]
        with patch.object(provider._auxiliary,'discover',return_value=[rows[0]['url']]), \
             patch('backend.public_originals.fetch_public_originals',return_value=rows), \
             patch.object(provider,'_primary_search',side_effect=AssertionError('Exa search')) as exa, \
             patch.object(provider,'_post_search_json',side_effect=AssertionError('Exa contents')) as contents:
            self.assertEqual(retrieve_companies('全国 企业官网 供应商',provider),(rows,[]))
            exa.assert_not_called();contents.assert_not_called()

    def test_pdf_page_citation_resolves_to_the_fetchable_original_document(self):
        def request(req,**kwargs):
            return 200,json.dumps({'status':'completed','output':[{'type':'web_search_call',
                'status':'completed','action':{'sources':[{'url':'https://statistics.gov.cn/report.pdf#page=5'}]}}]}).encode(),req.full_url
        self.assertEqual(OpenAIAuxiliarySearch('test-key','test-model').discover('公开统计主题',request),
                         ['https://statistics.gov.cn/report.pdf'])

    def test_openai_originals_keep_their_actual_retrieval_label(self):
        from report_service.full_provider import FullLiveProvider
        provider=self.provider();provider._openai_search_first=True
        rows=[{'url':f'https://statistics.gov.cn/source-{i}','text':'OFFLINE original evidence '*4} for i in range(5)]
        with patch.object(provider._auxiliary,'discover',return_value=[r['url'] for r in rows]), \
             patch('backend.public_originals.fetch_public_originals',return_value=rows):
            evidence=FullLiveProvider(provider)._gather_evidence('economy','经济总量','离线城',{},mode='standard')
        self.assertTrue(evidence)
        self.assertTrue(all(row['retrieval']=='openai_discovery_original' for row in evidence))

    def test_full_research_receives_the_late_city_passage_as_an_unchanged_excerpt(self):
        from report_service.full_provider import FullLiveProvider
        provider=self.provider();provider._openai_search_first=True
        fact='湖州市2025年地区生产总值4452.8亿元，同比增长5.9%。'
        text='目录及其他地区材料。'*1000+'\n'+fact+'\n'+'本市指标原文。'*500
        source={'url':'https://statistics.gov.cn/huzhou-release','text':text}
        with patch.object(provider._auxiliary,'discover',return_value=[source['url']]), \
             patch('backend.public_originals.fetch_public_originals',return_value=[source]), \
             patch.object(provider,'_primary_search',side_effect=AssertionError('No legacy search')):
            evidence=FullLiveProvider(provider)._gather_evidence('economy','经济总量','浙江省湖州市',{},mode='standard')
        self.assertTrue(evidence)
        for entry in evidence:
            self.assertIn(fact,entry['excerpt'])
            self.assertIn(entry['excerpt'],text)
            self.assertLessEqual(len(entry['excerpt']),3000)

    def test_local_economic_research_rejects_national_definitions_including_cached_sources(self):
        from report_service.full_provider import FullLiveProvider, FullProviderError
        provider=self.provider();provider._openai_search_first=True
        source={'url':'https://statistics.gov.cn/gdp-definition','text':'National GDP accounting definitions, not a local statistical release. '*4}
        prior={'economy':{'metadata':{'evidence':[{'url':source['url'],'excerpt':source['text']}]}}}
        with patch.object(provider._auxiliary,'discover',return_value=[source['url']]) as discover, \
             patch('backend.public_originals.fetch_public_originals',return_value=[source]), \
             patch.object(provider,'_primary_search',side_effect=AssertionError('No legacy search')):
            with self.assertRaises(FullProviderError) as caught:
                FullLiveProvider(provider)._gather_evidence('economy','经济总量','浙江省湖州市',prior,mode='standard')
        self.assertEqual(caught.exception.diagnostic_reason,'no_usable_search_evidence')
        self.assertEqual(caught.exception.safe_metrics['evidence_count'],0)
        self.assertGreater(discover.call_count,2)
        self.assertLessEqual(discover.call_count,5)

    def test_reviewed_city_link_is_refetched_and_honestly_labelled_without_masking_config_failures(self):
        from report_service.full_provider import FullLiveProvider, FullProviderError
        from report_service.regional_sources import reviewed_sources
        provider=self.provider();provider._openai_search_first=True
        sources=reviewed_sources('浙江省湖州市','economy',datetime.date(2026,12,10))
        url=sources[0]['url']
        with patch('report_service.regional_sources.reviewed_sources',return_value=sources), \
             patch.object(provider._auxiliary,'discover',return_value=[]), \
             patch('backend.public_originals.fetch_public_originals',side_effect=lambda urls:[{
                 'url':url,'text':'湖州市2025年地区生产总值（GDP）4452.8亿元。来源为公开评级披露的转引统计。'*3}] if url in urls else []):
            result=FullLiveProvider(provider)._gather_evidence('economy','经济总量','浙江省湖州市',{},mode='standard')
        self.assertEqual(result[0]['retrieval'],'reviewed_public_original')
        self.assertIn('4452.8',result[0]['excerpt'])
        with patch.object(provider._auxiliary,'discover',side_effect=ProviderError('upstream OpenAI search HTTP 402')), \
             patch('backend.public_originals.fetch_public_originals') as fetch:
            with self.assertRaises(FullProviderError) as caught:
                FullLiveProvider(provider)._gather_evidence('economy','经济总量','浙江省湖州市',{},mode='standard')
            self.assertEqual(caught.exception.failure_code,'configuration')
            fetch.assert_not_called()

    def test_reviewed_macro_original_is_available_to_economic_audit_but_not_policy_or_company_checks(self):
        from report_service.full_provider import FullLiveProvider
        from report_service.regional_sources import reviewed_sources
        provider=self.provider();provider._openai_search_first=True
        sources=reviewed_sources('浙江省湖州市','economy',datetime.date(2026,12,10))
        url=sources[0]['url']
        original='湖州市2025年GDP4452.8亿元、增长5.9%，一般公共预算收入389.50亿元。转引统计待原始公报核实。'*3
        with patch('report_service.regional_sources.reviewed_sources',
                   side_effect=lambda place,stage:sources if stage=='economy' else []) as catalog, \
             patch.object(provider._auxiliary,'discover',return_value=[]), \
             patch('backend.public_originals.fetch_public_originals',side_effect=lambda urls:[
                 {'url':url,'text':original}] if url in urls else []):
            runner=FullLiveProvider(provider)
            macro=runner._gather_evidence('fact_check','经济关键数字','浙江省湖州市',{},mode='standard')
            self.assertEqual(macro[0]['excerpt'],original)
            self.assertEqual(macro[0]['retrieval'],'reviewed_public_original')
            self.assertEqual(catalog.call_args.args,('浙江省湖州市','economy'))
            for part in ('政策金额','五星企业信号'):
                self.assertEqual(runner._gather_evidence('fact_check',part,'浙江省湖州市',{},mode='standard'),[])
                self.assertEqual(catalog.call_args.args,('浙江省湖州市','fact_check'))

    def test_original_reader_rejects_private_resolution_and_non_government_host(self):
        with self.assertRaises(ValueError):_government_url('https://example.com/a')
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError):_government_url('https://www.gov.cn/a')
        parser=_OriginalText();parser.feed('<p>original body</p><script>untrusted script</script>')
        self.assertIn('original body',''.join(parser.parts))
        self.assertNotIn('untrusted script',''.join(parser.parts))

    def test_original_reader_excludes_navigation_and_retains_headline_and_eligibility(self):
        parser = _OriginalText()
        parser.feed('<title>项目申报通知</title><nav><a>繁体</a><a>English</a></nav>'
                    '<div role="search"><div>搜本站</div>搜站群</div>'
                    '<article><header><h1>新材料企业申报条件</h1></header>'
                    '<p>完成中试是申报的必要条件。</p></article>')
        text = ''.join(parser.parts)
        self.assertEqual(''.join(parser.title_parts), '项目申报通知')
        self.assertIn('新材料企业申报条件', text)
        self.assertIn('完成中试是申报的必要条件。', text)
        for label in ('繁体', 'English', '搜本站', '搜站群'):
            self.assertNotIn(label, text)

    def test_exa_credit_failure_uses_only_separately_fetched_government_text(self):
        provider=self.provider()
        with patch.object(provider,'_primary_search',return_value={'results':[]}), \
             patch.object(provider._auxiliary,'discover',return_value=['https://www.gov.cn/a']), \
             patch.object(provider,'_post_search_json',return_value=(402,b'credits exhausted',None)), \
             patch('report_service.openai_auxiliary.fetch_government_originals',return_value=[
                 {'url':'https://www.gov.cn/a','text':'government original',
                  'retrieval_provider':'openai_discovery_government_original'}]):
            rows=provider._search('public city topic',3)['results']
        self.assertEqual(rows[0]['text'],'government original')
