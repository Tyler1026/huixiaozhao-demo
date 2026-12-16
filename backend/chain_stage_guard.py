"""Explicit disqualifiers shared by stage review and local operation review.

Passing these checks does not establish a fact. Callers still require an
affirmative predicate and evidence for the product and its local scope.
"""
import re

from .chain_assessment import _aliases

_EVENT = r'(?:量产|投产|投运|批产|生产(?!线)|运行|运营|交付|供货|建成|培育)'
_STAGE = {'A': _EVENT, 'B': r'(?:规划|计划|建设|开工|在建|推进|布局|培育|投资)',
          'C': r'(?:研发|研制|试验|试制|送样|中试|验证|在研)'}
_NEGATIVE = r'(?:未(?!来)|尚无|没有|不再|无法|不能|停止|中止|暂停|终止|取消|撤销|放弃|否认|并非)'
_DENIED = {grade: re.compile(_NEGATIVE + r'[^，,。；;]{0,16}' + event + '|' + event +
                            r'(?:工作|活动|项目|计划)?(?:已|已经)?(?:停止|暂停|中止|终止|取消|撤销|搁置)')
           for grade, event in _STAGE.items()}
_FUTURE = {grade: re.compile(r'(?:预计|预期|有望|计划|拟于|拟在|争取|力争|即将|明年|未来|预定|尚待|若能|一旦)'
                            r'[^，,。；;]{0,24}' + event + '|' + event +
                            r'(?:前|条件|能力|计划|目标|进度|要求|需求|准备|意向|可行性)')
           for grade, event in _STAGE.items() if grade != 'B'}
# Replace the literal node name with a marker before inspecting its role. A
# mention as a purchased input, application or accessory is not the output.
_OTHER_PRODUCT = re.compile(
    r'@(?:的)?(?:检测设备|测试设备|检测仪|测试仪|配套设备|加工设备|生产设备|配套材料|辅助材料|加工工具)'
    r'|(?:针对|面向|适配|用于|采用|使用|基于|搭载|装有|配备)[^，,。；;]{0,8}@(?:的|作为)'
    r'|以@(?:作为|为)(?:原料|原材料|材料|基材|基础)'
    r'|(?:采购|买入|购入|进口|外购|订购)(?:了|的)?@'
    r'|(?:考察|参观|调研|访问)[^，,。；;]{0,20}@')
_REMOTE = re.compile(r'(?:异地|外地|外省|外市|境外|海外)(?:分公司|子公司|工厂|生产基地|生产|代工|投产|量产)'
                     r'|(?:在|位于|由|委托|来自|的)(?:异地|外地|外省|外市|境外|海外)(?:企业|公司|厂商|基地)')
# A reporting company does not locate its subsidiaries or the factory it
# mentions. Require the site itself to be local if a new one is introduced.
_SECOND_SITE = re.compile(r'(?:公司|集团|工厂|厂)(?:的|在|位于|披露|称|表示|介绍|公告)?[，,]?\s*'
                          r'(?P<site>[\u3400-\u9fffA-Za-z0-9]{2,12}?)(?:分公司|子公司|生产基地|工厂|厂)')
_CORRECTION = re.compile(r'^(?:(?:上述|以上|此前|原)(?:表述|内容|说法|公告|信息|报道)(?:有误|不实|错误)'
                         r'|(?:现|特此)?(?:更正|纠正|澄清|勘误|撤回))')


def _wrong_role(statement, name, city):
    text = statement.replace(name, '@') if name else statement
    if _OTHER_PRODUCT.search(text) or _REMOTE.search(text):
        return True
    aliases = _aliases(city) + ['本地', '当地', '本市', '本区']
    if re.search(r'总部|注册地址|注册地', text) and not any(
            re.search(r'(?:位于|在)' + re.escape(alias) + r'(?:工厂|基地|产线)', text) for alias in aliases):
        return True
    for match in _SECOND_SITE.finditer(text):
        site = match['site']
        if not any(alias in site for alias in aliases) and not re.fullmatch(r'的?(?:自有|自建|所属|下属|旗下)', site):
            return True
    # The local party may merely be the customer of a non-local producer.
    for alias in aliases:
        before, sep, after = text.partition(alias)
        if sep and re.search(r'(?:企业|工厂|公司|厂)(?:为|向|给)$', before) and re.match(
                r'[^，,。；;]{0,14}(?:企业|工厂|公司|厂|客户)', after):
            return True
    return False


def _corrected(statement, paragraph):
    # Only an immediately following correction can retract this assertion.
    # Do not let an unrelated denial elsewhere in an archive erase it.
    if not paragraph or not statement:
        return False
    _, found, tail = paragraph.partition(statement.strip('。；;\n '))
    return bool(found and _CORRECTION.match(tail.lstrip('。；;，,\n ')))


def invalid_stage(statement, name, city, paragraph, grade):
    return bool(_DENIED[grade].search(statement)
                or (grade in _FUTURE and _FUTURE[grade].search(statement))
                or _wrong_role(statement, name, city)
                or _corrected(statement, paragraph))


def invalid_operation(statement, name, city, paragraph=''):
    """True for a contradicted or mismatched operation, never a positive verifier."""
    return invalid_stage(statement, name, city, paragraph, 'A')
