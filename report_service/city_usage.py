"""Bounded, public-city-only receipts. No prompts, model prose, HTTP headers or keys."""
from __future__ import annotations


def openai(response):
    usage = response.get('usage') or {}
    prefix = 'input' if 'input_tokens' in usage else 'prompt'
    details = usage.get(prefix + '_tokens_details') or {}
    writes = details.get('cache_write_tokens_details') or {}
    calls = [item for item in response.get('output', []) if item.get('type') == 'web_search_call']

    def count(n):
        return n if type(n) is int and n >= 0 else 0

    return dict(inputTokens=count(usage.get(prefix + '_tokens')),
                outputTokens=count(usage.get('output_tokens', usage.get('completion_tokens'))),
                cachedTokens=count(details.get('cached_tokens')),
                cacheWriteTokens=count(details.get('cache_write_tokens')),
                longWriteTokens=count(writes.get('ttl_12h_tokens')),
                toolCalls=sum(item.get('status') == 'completed' for item in calls),
                toolRecords=len(calls))


def totals(metrics):
    """Estimates in CNY at the documented standard rates, using measured usage."""
    rows = metrics.get('searchReceipts', []) + metrics.get('modelReceipts', [])
    amount = 0
    for row in rows:
        total, cached, written, output = (row.get(k, 0) for k in
                                          ('inputTokens', 'cachedTokens', 'cacheWriteTokens', 'outputTokens'))
        if row['tier'] in ('high', 'max'):
            amount += 2 * (total - cached) + .04 * cached + 8 * output
        else:
            amount += 7 * (8 * (total - cached - written) + .4 * cached + 10 * written
                           + 10 * row.get('longWriteTokens', 0) + 40 * output + 10000 * row.get('toolCalls', 0))
    return dict(estimatedCNY=round(amount / 1e6, 6), usdCny=7, attempts=len(rows),
                unmetered=sum(not row.get('inputTokens') for row in rows))
