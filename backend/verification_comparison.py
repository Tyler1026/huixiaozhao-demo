"""Conservative observation checks for verification-assisted KB replacements.

Manual edits remain explicit human actions. Model comparisons cannot by themselves
authorize replacing an observation with another period, unit, scope or subject.
"""
import re


def comparison_issue(comparison):
    if (not isinstance(comparison, dict)
            or set(comparison) != {'name', 'fileVal', 'kbVal', 'raw'}
            or any(not isinstance(v, str) or not v.strip() or len(v) > 8000
                   for v in comparison.values())):
        return '对照信息不足，请人工核实后另行保存'
    if re.search(r'待确认|待核实|需核实|需人工|存疑|尚未核实|无法核验|不可比|不能判|不构成|无数据冲突|无冲突|不存在.*矛盾|并非不一致|不是不一致|不同年份|跨年|并非.*冲突|不应.*冲突|(?:年份|年度|主体|地区|区域|单位|口径|时期).{0,8}(?:不同|不一致|不明|不详|待|缺失)', comparison['raw']):
        return '年份、主体或统计口径尚未核实，保留原记录'
    name = re.sub('GDP', '地区生产总值', comparison['name'], flags=re.I)
    left, right = comparison['fileVal'], comparison['kbVal']

    def tokens(text, pattern):
        return '|'.join(sorted(set(re.findall(pattern, text))))

    patterns = [
        (r'(?:19|20)\d{2}(?=年|年度|\b)', '年份'),
        (r'全年|上半年|下半年|\d{1,2}月(?:\d{1,2}日)?|一季度|二季度|三季度|四季度|第一季度|第二季度|第三季度|第四季度|[1-4]季度|截至\d{1,2}月|前\d{1,2}月', '统计时期'),
        (r'万元/人|元/人|万亿元|亿元|万元|美元|人民币|万人次|万人|人次|万吨|万家|万户|万台|万元/人|元/人|平方公里|平方米|元|吨|家|户|台|%|％', '单位'),
        (r'全市|全区|全县|市辖区|财年|自然年|规模以上|规上|全口径|规下|规模以下|常住人口|户籍人口|同比|环比|累计|当期|不变价|现价', '统计口径'),
    ]
    def canonical(value):
        return value.replace('规上', '规模以上').replace('规下', '规模以下').replace('％', '%')

    for i, (pattern, label) in enumerate(patterns):
        a = canonical(tokens(left, pattern) or tokens(name, pattern))
        b = canonical(tokens(right, pattern) or tokens(name, pattern))
        expected = canonical(tokens(name, pattern))
        if a != b or expected and a != expected or i == 0 and '|' in a:
            return label + '不同或信息不全，请分别保留并核实'
    subject = r'[\u4e00-\u9fff]{2,12}?(?:省|市|县|区)|[\u4e00-\u9fffA-Za-z]{2,24}(?:有限公司|集团公司)'
    def subjects(text):
        return tokens(re.sub(r'(?:19|20)\d{2}年|地区生产总值|实现|完成|位于|来自|全市|全区|全县', '', text), subject)
    a, b = subjects(left) or subjects(name), subjects(right) or subjects(name)
    if a and b and a != b:
        return '主体或地区不同，请分别保留并核实'
    return ''
