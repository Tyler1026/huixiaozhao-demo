"""The public city survey has its own OpenAI settings. Never mutate shared configuration."""
from __future__ import annotations

import json
import urllib.request

from . import city_deepseek, city_usage
from .model_routing import openai_payload
from .providers import OpenAIResearchProvider, ProviderError

CITY_MODEL = 'gpt-6.3-astra'
CHAT_URL = 'https://api.openai.com/v1/chat/completions'


class CityOpenAIProvider(OpenAIResearchProvider):
    """Use only the selected model, even when the site's fallback is configured."""
    research_profile = 'city-v3/' + CITY_MODEL + '/medium/high'
    max_fact_tokens = 12000
    search_deadline_seconds = 80
    discovery_limit = 10

    tiered = False
    search_limits = {'high': 120, 'max': 150, 'gpt': 75}

    def discover_city(self, task):
        tier = task['tier']
        if tier != 'gpt':
            return city_deepseek.discover(task['query'], tier, self._city_key, self._request,
                                          timeout=self.search_limits[tier])

        # A request-local wrapper keeps concurrent GPT receipts isolated.
        receipt = dict(model=CITY_MODEL, effort=self._auxiliary.effort)

        def request(req, **kwargs):
            status, raw, final = self._request(req, **kwargs)
            if status == 200:
                obj = json.loads(raw)
                receipt.update(city_usage.openai(obj))
                receipt['reason'] = obj.get('status') if obj.get('status') in ('completed', 'incomplete') else 'other'
            return status, raw, final

        urls = self._auxiliary.discover(task['query'], request, max_sources=20, company_mode=False)
        return [{'url': url} for url in urls], receipt

    def _post_json(self, url, payload):
        if url != CHAT_URL or payload.get('model') != CITY_MODEL:
            raise ProviderError('unexpected city model destination')
        body = openai_payload(payload)
        body.update(reasoning_effort='high', store=False)
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.api_key})
        return self._request(req, timeout=self.chat_timeout)


def research_mode(env):
    """Shared by the worker and health handler. Never report a credential or a raw setting."""
    mode = env.get('HXZ_CITY_RESEARCH_MODE', 'auto')
    if mode not in ('auto', 'tiered', 'openai'):
        return 'misconfigured'
    if env.get('HXZ_PRIMARY_PROVIDER') != 'openai':
        return 'misconfigured' if mode == 'tiered' else 'legacy'
    # The general report fallback credential should not enable paid discovery.
    dedicated = (env.get('HXZ_CITY_DEEPSEEK_KEY') or '').strip()
    if mode == 'tiered':
        return 'tiered' if dedicated or (env.get('DEEPSEEK_API_KEY') or '').strip() else 'misconfigured'
    return 'tiered' if dedicated and mode == 'auto' else 'openai'


def city_provider(env):
    mode = research_mode(env)
    if mode == 'misconfigured':
        raise ValueError('invalid city research configuration')
    # Existing installations without OpenAI keep their configured provider.
    if env.get('HXZ_PRIMARY_PROVIDER') != 'openai':
        return OpenAIResearchProvider.from_env(env)
    settings = dict(env, HXZ_MODEL_NAME=CITY_MODEL, HXZ_MODEL_URL=CHAT_URL,
                    HXZ_MODEL_KEY=env.get('OPENAI_API_KEY', ''),
                    HXZ_MODEL_CHAT_TIMEOUT='120', HXZ_OPENAI_AUX_MODEL=CITY_MODEL)
    live = CityOpenAIProvider.from_env(settings)
    if live.enabled:
        live._auxiliary.effort = 'medium'
        live._auxiliary.max_tools = 3
        live._auxiliary.output_budget = 3200
        live._auxiliary.timeout = 75
        if mode == 'tiered':
            key = (env.get('HXZ_CITY_DEEPSEEK_KEY') or '').strip() or env['DEEPSEEK_API_KEY'].strip()
            live.tiered = True
            live._city_key = key
            live.research_profile = 'city-v4/deepseek-flash/high+max/gpt-6.3-astra/medium/high'
    return live
