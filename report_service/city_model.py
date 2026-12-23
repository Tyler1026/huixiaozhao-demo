"""The public city survey has its own OpenAI settings. Never mutate shared configuration."""
from __future__ import annotations

import json
import urllib.request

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

    def _post_json(self, url, payload):
        if url != CHAT_URL or payload.get('model') != CITY_MODEL:
            raise ProviderError('unexpected city model destination')
        body = openai_payload(payload)
        body.update(reasoning_effort='high', store=False)
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.api_key})
        return self._request(req, timeout=self.chat_timeout)


def city_provider(env):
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
    return live
