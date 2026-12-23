"""Locate public recruitment directions and projects in retrieved originals.

These candidate selectors do not establish unmet demand, a formal industrial plan,
or even project progress. The caller still reviews relevance and the proposed use.
"""
import hashlib
import re
from datetime import date
from urllib.parse import urlsplit


# Match one complete controlling verb and its own object list. Do not transfer an
# action from another clause, another paragraph, or a column heading in a table.
_OBJECTS = r'(?P<names>[\u3400-\u9fffA-Za-z0-9·+./、-]{2,100}?)'
_PREFIX = r'(?:我市|全市|本市|我局|下一步)?(?:将|计划|拟)?(?:积极|大力|重点|着力|精准|持续|有序)?'
_DIRECTION = re.compile(
    _PREFIX + r'(?:加快)?(?:引进|招引|引入)' + _OBJECTS +
    r'(?:等)?(?:相关|配套|生产|制造|领域)?(?:企业|厂商|制造商|生产商)')
_PROJECT = re.compile(
    _PREFIX + r'(?:(?:加快(?:推进|推动)?|推进|推动|实施|启动|开工建设|建设)' + _OBJECTS +
    r'(?:等)?项目(?:建设|开工|落地|实施)|(?:加快)?(?:打造|建设|新建|筹建|启动|推进|实施)'
    r'(?P<place>[\u3400-\u9fffA-Za-z0-9·+./-]{2,38}(?:基地|平台|园区|中心|实验室|生产线|项目)))')
_NON_TARGET = re.compile(
    r'(?:一批|一批次|若干|更多|相关|配套|重大|重点|特色|龙头|优质|优强|高质量|高端|核心|'
    r'创新|中小|大型|头部|关键|新兴|优质高效|先进|产业链|上下游|科技型|规上|高新技术|'
    r'技术|材料|产品|产业|项目|企业|工程|公司|装备|设备|制造|平台|园区|基地|中心|等|其他|专业|产业化)+')
_DISQUALIFY = re.compile(
    r'不再|不得|不能|不予|不宜|不支持|不建议|严禁|禁止|无需|未能|未予|未采纳|暂缓|暂不|'
    r'取消|否决|否认|停止|暂停|终止|撤回|撤销|放弃|叫停|搁置|尚未|没有|无意|无计划|'
    r'已(?:于|经|引进|招引|建成|投产|完成)|曾经|去年|以往|原计划|此前|回顾|'
    r'建议|提案|来信|您提出|贵方|引用|摘自|转述|未同意|未通过|暂无|未批准|'
    r'外市|外省|外地|异地|外埠|其他城市|兄弟城市|市外|省外|域外|外地区|'
    r'对标|考察|学习借鉴|参照|借鉴|案例|示例|建议稿|征求意见|草案|'
    r'表格|一览表|项目清单|产能表|厂区或项目|在建产能|规划表|\||\t')
_INVALID = re.compile(r'已失效|已废止|作废|已到期|过期|效力[：:]?\s*(?:失效|废止)|征求意见稿')
_HEADING = re.compile(r'(?m)^[ \t]*(?:(?P<main>[一二三四五六七八九十]+、)|（[一二三四五六七八九十]+）)[^。；！？\n\f]{2,65}$')
_DATE = r'(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日'
_PAGE = re.compile(r'(?:\r?\n)?[ \t]*[—－-][ \t]*\d{1,4}[ \t]*[—－-][ \t\r\n]*\f[ \t]*')
_RETRACTION = re.compile(
    r'^[。；;]\s*(?:但|不过|该|以上|上述|此项|前述).{0,24}(?:未获批|未(?:获|予)?(?:采纳|通过|批准)|并未|不属实|不再|失实|终止|停止|取消|搁置|暂停|否决)')


def _active(match):
    try:
        issued = date(*map(int, match.groups()[:3]))
    except ValueError:
        return False
    today = date.today()
    return issued.year == today.year and issued <= today


def _original(row, city, *, direct=False):
    if not isinstance(row, dict) or not isinstance(city, str) or row.get('city_record'):
        return
    government = row.get('source_type') == 'government'
    if not direct and not government:
        return
    try:
        url = urlsplit(row.get('url') or '')
        if (url.scheme != 'https' or not url.hostname or url.username is not None or url.port not in (None, 443)
                or government and not re.fullmatch(r'(?:[a-z0-9-]+\.)+gov\.cn', url.hostname)):
            return
    except (TypeError, ValueError, AttributeError):
        return
    quote = row.get('quote')
    text = row.get('_fulltext', quote if direct else None)
    if (not isinstance(text, str) or not isinstance(quote, str) or not quote.strip()
            or text.count(quote) != 1 or _INVALID.search(text)
            or row.get('fulltext_sha256') not in (None, hashlib.sha256(text.encode()).hexdigest())):
        return
    city = city.strip() if direct else city.strip().removesuffix('市')
    if not re.fullmatch(r'[\u3400-\u9fff]{2,12}', city):
        return
    ranges = []
    for field in ('_excluded_ranges', 'excludedRanges'):
        spans = row.get(field, ())
        if not isinstance(spans, (tuple, list)) or any(
                not isinstance(r, (list, tuple)) or len(r) != 2 or not all(type(n) is int for n in r)
                or not 0 <= r[0] < r[1] <= len(text) for r in spans):
            return
        ranges.extend(spans)
    for limit in re.finditer(r'有效期(?:截至|至|到)\s*(20\d{2})年(?:\s*(\d{1,2})月\s*(\d{1,2})日)?', text):
        try:
            if date(int(limit[1]), int(limit[2] or 12), int(limit[3] or 31)) < date.today():
                return
        except ValueError:
            return
    start = text.index(quote)
    return text, start, start + len(quote), city if direct else city + '市', ranges


def _foreign(value, city):
    value = value.replace(city, '').replace('市场', '')
    return bool(re.search(r'(?<![我本全各])市(?!场|域|级|属)|(?:在|赴|前往)(?!我市|本市|规划|建设|筹建|施工|实施|投产|开工|运营)[\u3400-\u9fff]{2,8}[，,]', value))


def _authority(text, start, end, city):
    """Return issuer, document type and the original spans needed to verify it."""
    head = text[:min(1600, start)]
    year = date.today().year
    title = re.search(r'(?m)^[ \t]*(' + city + r'(?:[\u3400-\u9fff]{2,16}?(?:局|委员会)|人民政府))'
                      r'关于[^。\f]{2,85}?(?:答复|回复)[^。\f]{0,16}?函[ \t]*$', head)
    if title:
        issuer = title[1]
        answer = re.compile(r'(?:现|办理情况)(?:将[^。\n]{1,30})?(?:答复|回复)如下[：:]').search(
            text, title.end(), start)
        sign = re.compile(r'(?m)^[ \t]*' + issuer + r'[ \t]*$').search(text, start)
        if not answer or not sign or sign.start() < end:
            return
        issued = re.compile(r'(?:^[ \t]*|' + issuer + r'办公室[ \t]*)' + _DATE, re.M).search(
            text, sign.end(), sign.end()+220)
        if not issued or not _active(issued):
            return
        required = [title, answer, sign, issued]
        kind = 'official_reply'
    else:
        # A web page title alone (even on a government host) cannot authenticate a report.
        title = re.search(r'(?m)^' + str(year) + r'年(' + city +
                          r'(?:人民)?政府)工作报告(?:（全文）)?[ \t]*$', head)
        published = re.search(r'发布时间[：:]\s*(20\d{2})-(\d{1,2})-(\d{1,2})', head)
        event = re.search(_DATE + r'在([\u3400-\u9fff]{2,12}市)第[^。\n]{1,20}人民代表大会[^。\n]{1,20}会议上', head)
        speech = re.search(r'我代表市人民政府[，,]向大会报告工作[，,]请予审议', head)
        # Never borrow an excluded statistic's shared evidence span as positive
        # support. A contradictory meeting location must still veto the match.
        if event and (event[4] != city or not _active(event)):
            return
        dated = published or event
        if (not title or not dated or not _active(dated) or not speech
                or not title.end() < dated.start() < speech.start()):
            return
        issuer = title[1]
        kind = 'government_work_report'
        required = [title, speech, dated]
    if '草案' in text[:required[1].start()]:
        return
    scope = text[required[1].end():start]
    if re.search(r'(?m)^[ \t]*(?:附件|附录|附表|相关链接|相关阅读|转载|来信|建议原文|提案原文|'
                 r'[^\n]{0,26}政府工作报告|[^\n]{2,20}局关于.*答复)', scope):
        return
    headings = list(_HEADING.finditer(text, required[1].end(), start))
    if not headings:
        return
    main = next((m for m in reversed(headings) if m['main']), None)
    if not main:
        return
    if kind == 'government_work_report':
        if str(year) + '年' not in main[0] or not re.search(r'工作|任务|安排|举措', main[0]):
            return
    elif not re.search(r'下一步|下阶段|工作安排|工作计划|工作举措', main[0]):
        return
    for section in (main, headings[-1]):
        if _foreign(section[0], city) or _DISQUALIFY.search(section[0]):
            return
        required.append(section)
    return issuer, kind, [m.span() for m in required]


def _clean(raw):
    # Keep a reverse index. A page footer is removable only at a real page break.
    skipped = {i for m in _PAGE.finditer(raw) for i in range(*m.span())}
    positions = [i for i, c in enumerate(raw) if i not in skipped and not c.isspace()]
    return ''.join(raw[i] for i in positions), positions


def _references(row, city, purpose):
    if purpose not in ('public_direction', 'project_followup'):
        return
    pattern = _DIRECTION if purpose == 'public_direction' else _PROJECT
    source = _original(row, city)
    if not source:
        return
    text, start, end, city, excluded = source
    authority = _authority(text, start, end, city)
    if not authority:
        return
    issuer, kind, spans = authority
    paginated = '\f' in text or urlsplit(row['url']).path.lower().endswith('.pdf')
    if (_HEADING.search(text[start:end])
            or any(a < right and left < b for a, b in spans + [(start, end)] for left, right in excluded)):
        return

    def fragment(left, right):
        return dict(start=left, end=right, quote=text[left:right])

    # Read the surrounding statement too, so a clipped citation cannot erase
    # "未采纳" or the name of a different jurisdiction.
    lower = max(spans[-1][1], start-650)
    for statement in re.compile(r'[^。！？!?；;]+').finditer(text, lower, min(len(text), end+650)):
        if statement.end() <= start or statement.start() >= end:
            continue
        raw = statement[0]
        normalized, offsets = _clean(raw)
        if (len(raw) > 640 or _DISQUALIFY.search(raw) or _DISQUALIFY.search(normalized)
                or _foreign(normalized, city) or re.search(r'[“”《》「」]|(?:^|\n)\s*(?:注|例|摘录)[：:]', raw)
                or re.search(r'\n[ \t]*\n', raw) or '\f' in _PAGE.sub('', raw)):
            continue
        for part in re.finditer(r'[^，,：:]+', normalized):
            action = pattern.fullmatch(part[0])
            if not action:
                continue
            left = statement.start()+offsets[part.start()]
            right = statement.start()+offsets[part.end()-1]+1
            cue = _PAGE.sub('', text[left:right])
            if (not start <= left < right <= end or text.count(text[left:right], start, end) != 1
                    or ('\n' in cue and (not paginated or re.search(
                        r'\n[ \t]+|(?:引进|招引|引入|打造|建设|推进|加快|等)\r?\n', cue)))):
                continue
            before = text[max(lower, text.rfind('\n', lower, left), left-320):left]
            after = text[statement.end():statement.end()+50]
            if (_foreign(before, city) or re.search(r'(?:提案|来信|建议|代表|委员).{0,30}[:：]', before)
                    or _RETRACTION.match(after)):
                continue
            for name in (action['names'] or action['place']).split('、'):
                if (not 2 <= len(name) <= 40 or _NON_TARGET.fullmatch(name)
                        or re.search(r'项目建设|引进|招引|加快|推动|推进|一批|若干|[个家]以上|.{2}[和及与].{2}|等$|^的', name)
                        or not re.search(r'[\u3400-\u9fffA-Za-z]', name)):
                    continue
                yield dict(focus=name, issuer=issuer, kind=kind, context=fragment(*spans[0]),
                           match=fragment(left, right), section=fragment(*spans[-1]))


def public_reference(row, city, focus, *, purpose):
    """Only an exact, independently recovered object may be selected."""
    return next((item for item in _references(row, city, purpose) if item['focus'] == focus), None)


def direction_targets(row, city):
    return list(dict.fromkeys(r['focus'] for r in _references(row, city, 'public_direction')))


def project_targets(row, city):
    return list(dict.fromkeys(r['focus'] for r in _references(row, city, 'project_followup')))


def direct_project(row, city, focus):
    """A direct local project statement needs no cross-paragraph attribution.

    This path cannot rescue a failed government report or reply. A project in
    planning can warrant a follow-up; that does not verify a later milestone.
    """
    source = _original(row, city, direct=True)
    if not source or not isinstance(focus, str):
        return False
    text, start, end, city, excluded = source
    if (any(start < b and a < end for a, b in excluded)
            or re.search(r'政府工作报告|建议答复|答复意见|答复如下|回复如下|(?:回复|答复)[^。\n]{0,12}函|'
                         r'征求意见|草案|来信|提案原文|在建产能|厂区或项目|规划表',
                         str(row.get('title') or '') + '\n' + text)
            or not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9·+./-]{2,48}(?:项目|平台|基地|园区|场景|中心|生产线|实验室|工程|研发任务)', focus)
            or re.search(r'建设|推进|启动|规划|筹建|打造|落地|在建|开工|建成|建议|外地|取消|暂缓|未获|尚未', focus)
            or _NON_TARGET.fullmatch(focus)):
        return False
    short = re.sub(r'(?:自治州|地区|省|市|区|县)$', '', city)
    region = '(?:' + city + ('|' + short if len(short) >= 2 else '') + ')'
    if city == short:
        region += '市?'
    name = re.escape(focus)
    stage = (r'(?:现已|正在|已|正|仍在|处于|尚在|计划|拟|将)?(?:正式|全面)?'
             r'(?:投产|投运|投用|落地|在建|开工|规划|筹建|竣工|施工|建成|运营|启动|建设)(?:中|阶段|建设|运行)?')
    action = r'(?:正在|正|已|加快|拟|计划|将)?(?:推进|推动|启动|规划|筹建|打造|实施|建设|开工建设|建成)'
    direct = re.compile(r'(?:(?:位于|在)?' + region + '(?:的)?(?:' + action + name +
                        r'(?:建设|落地|开工)?|' + name + stage + ')|' + name + '(?:已)?在' + region + stage + ')')
    for match in re.compile(r'[^。；;！？!?\n]+').finditer(text, max(0, start-650), min(len(text), end+650)):
        if match.end() <= start or match.start() >= end:
            continue
        sentence = match[0]
        if (len(sentence) > 640 or _foreign(sentence, city if short != city else city + '市')
                or _RETRACTION.match(text[match.end():match.end()+50])
                or re.search(r'(?:建议|转述|来信|举例|案例|表格)[^\n。]{0,20}[:：]\s*$', text[max(match.start()-55, 0):match.start()])
                or re.search(r'建议|提案|答复|取消|撤销|终止|停建|暂停|暂缓|叫停|搁置|撤回|否认|不再|未采纳|'
                             r'未获批|未批准|不属实|外地|异地|考察|借鉴|案例|引用|“|”|表格|\||\t', sentence)):
            continue
        # Anchor the named location, initiative and action to the same clause.
        clause = re.split(r'[，,]', sentence, maxsplit=1)[0]
        if direct.fullmatch(clause) and start <= match.start() and match.start()+len(clause) <= end:
            return True
    return False
