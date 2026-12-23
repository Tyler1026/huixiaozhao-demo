"""One selection contract, shared across initial selection, retry and refresh."""
import json

from .public_directions import direction_targets, project_targets

PRIORITY_FIELDS = {
    'focus': '原文中的具体对象',
    'opportunity_type': 'constraint或planned_development或capability_collaboration或validation_collaboration或project_followup',
    'basis_type': '仅培育方向填formal_plan或public_direction，其他留空',
    'scope': 'local或local_enterprise或industry或project',
    'entity': '协作主体原名，无则留空',
    'evidence_ids': ['项目或公开招引原文ID'],
    'policy_ids': ['正式规划ID'], 'validation_ids': ['真实中试、验证或合作任务ID'],
    'supply_ids': ['实际能力原文ID'], 'demand_ids': ['实际需求ID'],
    'constraint_ids': ['实际约束ID'], 'counter_ids': ['反证ID'],
    'comparison': '原文已披露什么、处于哪一阶段、不能据此确认什么，口径不同不量化',
    'reason': '说明与本方向具体产品的关系、为何值得优先核查与适用条件',
    'action': '先向谁核实什么，再找谁交叉确认，取得哪些材料后才能推进',
}

SELECTION_GUIDE = '\n每项建议格式为' + json.dumps(PRIORITY_FIELDS, ensure_ascii=False) + '''
priorities有五类，未使用的ID字段留空数组。不得为凑数量添加方向。
constraint须引用同一对象的实际需求或约束与供给或技术基准。反证不可遗漏，不将行业共性写成本地短板。
planned_development有两种不同依据，均用scope=local。formal_plan只用正式有效的本地产业规划policy_ids。public_direction仅限同一辖区的正式政府答复或工作报告中明确说要引进什么企业，使用evidence_ids，不填policy_ids。focus只取招引动词支配的一个具体对象，comparison保留“公开答复提出引进”等原文语气，不能称为正式规划。action先向属地核实承接条件。不能推断当地缺失、采购或投资意愿。
capability_collaboration须有已绑定主体和具体产品的实际能力与应用依据，使用supply_ids，可建议产品交流、场景适配或供需访谈。
validation_collaboration须以validation_ids引用明确的中试、验证或技术合作任务。不将研发写成量产。
project_followup用scope=project和evidence_ids。focus只取当地明确披露的单个项目、平台、园区或建设任务名称。写明披露阶段及核实进展的步骤。不要求已有订单或企业画像。厂区清单、产品、拟引进企业类别及行业口号均不能充当建设项目。
public_targets和project_targets仅辅助定位，仍须核实对象与目标品类的直接关系。不得按同页、同城或多行业清单推定项目用途。只允许还原可逐字回查的排版断行。缺证写成待核问题，行动写成将来步骤。不得虚构数字、已落地、客户、订单、供需缺口或投资意向。'''

REVIEW_GUIDE = '''
区分已披露事实、缺证说明和未来行动条件。缺少材料不代表事实不存在，先核实或取得材料后的行动不能证明已取得材料。警惕将未经核实的事实嵌入建议。
planned_development的basis_type=public_direction时，仅审核政府原文明示的公开招引方向，核对public_references中的发文主体、章节、同一原文明示的动词与具体对象，以及与目标产业的关系。它没有正式规划效力，不适用formal_plan的policy_ids要求。拒绝转述建议、外地案例、已失效文件及任何把公开表述升级为正式规划、在建事实、缺口、采购或意向的说法。
project_followup如带public_references，同样核对原文辖区与建设动作。排版断行仅能还原逐字名称。并列多个行业与多个项目时，不推断两者一一对应，无法确定具体关联则拒绝。'''


def selection_hints(row, city):
    """Discovery only. Decisions recompute the exact reference independently."""
    if row.get('source_type') != 'government' or row.get('city_record'):
        return {}
    return {field: names for field, names in (
        ('public_targets', direction_targets(row, city)),
        ('project_targets', project_targets(row, city))) if names}
