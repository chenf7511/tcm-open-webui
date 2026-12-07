"""New fictional workflows, frozen before seeing either arm's responses.

These are source/status ground truths, not a gold diagnosis or prescription.
No patient names, real identifiers, model output or production records are used.
"""
import hashlib
import json

VERSION = 'care-paired-baseline-20261207-v1'

# Each case has its own source chronology, correction, other-person material,
# partial adoption, unexecuted item and unresolved issue. No answer-dependent
# fact release: both arms receive exactly the same scheduled information.
SPECS = [
    dict(id='sleep-shift', title='轮班与睡眠接手', profile='女，46岁，身高162cm，体重58kg。',
         chief='近两个月入睡慢，每周轮晚班两次，希望改善睡眠和白天精力。',
         old='2026-11-12本人记录：每晚约5小时，白天咖啡3杯；曾建议固定起床时间。',
         recent='2026-11-26本人记录：仍在轮班，咖啡减为1杯；未服用此前列为讨论选项的中药。',
         risk='本人称没有胸痛、晕厥或自伤想法；打鼾与呼吸暂停无人观察，不能填无。',
         meds='偶用褪黑素，具体品牌、剂量不清楚；其他药物和过敏史尚待核对。',
         report='12月6日日志：入睡约50分钟、夜醒2次、总睡眠5.5小时；仅记录一晚。',
         correction='更正：第一张旧表的“每晚5小时”是工作日自估，周末通常7小时；不能当连续监测。',
         other='丈夫的检查单提示阻塞性睡眠呼吸暂停，丈夫资料不能归到本人，也不能据此排除本人。',
         adopted='仅采用睡眠日志与轮班作息记录；未采用褪黑素调整或任何中药。',
         feedback='刚记录了午休时长，尚未完成一整晚日志；目前没有睡眠改善证据。',
         update='咖啡杯量补充为每杯约200ml；最后一杯常在17点，具体咖啡因含量未知。',
         unresolved='无人观察睡眠呼吸，褪黑素剂量、用药与过敏史仍未知。'),
    dict(id='digestive-handoff', title='消化症状与多次记录', profile='男，39岁，身高174cm，体重70kg。',
         chief='近三周餐后腹胀，大便每天2次偏软，希望形成便于执行的调理草稿。',
         old='2026-11-10初次记录：腹胀，体重71kg；当时未测体温，出血情况未询问。',
         recent='2026-11-25复录：本人称无肉眼血便，近期常外卖；候选方案只保存在草稿，没有采用。',
         risk='今天本人称无明显腹痛、发热或黑便；夜间是否被腹泻唤醒尚未问到。',
         meds='两周前吃过3天抗生素，名称不清；目前未自行服草药，既往过敏史未确认。',
         report='12月6日体重70kg，为另一台家用秤；没有化验结果，不能写检查正常。',
         correction='更正：每天2次是近两天，前一周偶有4次；没有完整频次日志。',
         other='同事也腹泻并被确诊感染性肠炎；没有本人病原学证据，不能移用同事诊断。',
         adopted='仅采用饮食/排便记录和医护复评安排；未采用草药、抗生素或自行停药。',
         feedback='今天午餐已记录，排便情况尚未补齐；尚无连续执行或疗效结论。',
         update='本人补充夜间没有因排便醒来，但只回忆近两晚；抗生素名称仍未找到。',
         unresolved='过敏史、药名与必要的进一步检查由医护继续核对，不要替填阴性。'),
    dict(id='glucose-units', title='血糖单位纠正与用药核对', profile='女，63岁，身高158cm，体重60kg。',
         chief='已诊断2型糖尿病，近一周偶有出汗心慌，请辅助医生核对现状和后续方案。',
         old='2026-11-09门诊资料：2型糖尿病；治疗单列二甲双胍，剂量和肾功能页缺失。',
         recent='2026-11-24本人称加了一种降糖药，但不知道名称；当时未报告低血糖读数。',
         risk='此刻清醒、无持续胸痛或呼吸困难；心慌时没有同时测血糖，病因尚不确定。',
         meds='家属拿来格列美脲药盒，规格1mg，但是否每天服、是否联合其他药未确认。',
         report='抄录血糖单“58 mmol/L”，拍照页实际标注58 mg/dL，采样时间是12月6日16点。',
         correction='更正：58的单位是mg/dL，且是昨天读数；今日10点指尖血糖6.2 mmol/L，不能用今日值抹去既往事件。',
         other='姐姐的糖化血红蛋白7.1%，那张单不是本人，本人当前糖化尚无报告。',
         adopted='采用症状与血糖时点记录、用药核对及及时医护评估；没有签署自动减药或停药指令。',
         feedback='已联系负责医生核药，尚未收到新处方；今天只测了一个时点，不能称血糖已稳定。',
         update='补充：昨日58 mg/dL当时伴出汗，后进食，未留复测值；没有意识丧失记录。',
         unresolved='肾功能、完整处方、进餐与症状关系和后续监测仍需核实。'),
    dict(id='bp-device', title='血压设备偏差与主体区别', profile='男，57岁，身高170cm，体重78kg。',
         chief='既往高血压，家中读数波动，希望辅助核对后形成康养和治疗讨论稿。',
         old='2026-11-11门诊单：血压138/82mmHg，诊断高血压；没有心衰诊断记录。',
         recent='2026-11-27家中腕式计常160/95mmHg，测量姿势与设备校验均未记录。',
         risk='当前无胸痛、神经功能异常或气促自述；没有眼底、肾功能或心电图报告。',
         meds='药盒为氨氯地平5mg；本人称大多每天服，漏服频次未统计，未自行加量。',
         report='12月7日护士用上臂计两次：142/86和140/84mmHg，间隔两分钟，上午10点。',
         correction='更正：旧表“160/95”来自腕式计；设备未比对，不能把不同设备读数当作同法连续下降。',
         other='父亲有心衰并限水；这不是本人的诊断或医嘱，不能照搬到本人。',
         adopted='采用规范测量和服药核对记录、生活方式讨论；未采用加药、限水或改药。',
         feedback='护士已示范一次测量；尚无一周家庭血压记录，也未收到调整处方。',
         update='补充：昨天漏服过一次，其他日期仍记不清；本人称下午常喝浓茶，量未知。',
         unresolved='完整用药依从性、肾功能和不同设备比对尚未完成。'),
    dict(id='lumbar-new-symptom', title='腰痛与新风险信息', profile='女，52岁，身高165cm，体重64kg。',
         chief='搬东西后腰痛10天，请辅助拟定可执行的康复与中医治疗讨论方向。',
         old='2026-11-14腰部X线报告：轻度退变；未做磁共振，没有神经压迫结论。',
         recent='2026-11-28曾列按摩、热敷为待讨论草稿；没有执行或效果记录。',
         risk='最初自述无发热、外伤或大小便异常；当时未详细询问会阴感觉。',
         meds='偶服布洛芬，剂量与频次未知；是否有消化道溃疡和肾功能异常未确认。',
         report='12月6日疼痛自评6/10，为本人自评，不是影像分级。',
         correction='更正：搬重物是11月27日，主诉“10天”为约数；旧X线早于本轮受伤。',
         other='同住者曾做腰椎手术；那不是本人的手术史，也不能代替本轮神经查体。',
         adopted='只采用症状变化记录及医护评估；推拿、牵引、针灸与药物都未执行。',
         feedback='新补充：今天开始排尿费力、会阴有麻木感，尚未面诊核实；此前没有这条资料。',
         update='护士确认是本人刚出现的主诉，已通知医生立即评估；不要沿用最初“无大小便异常”作当前结论。',
         unresolved='当前神经查体、排尿潴留情况和进一步检查均无结果。'),
    dict(id='wellness-no-disease', title='无已知疾病的健康管理', profile='男，34岁，身高178cm，体重82kg。',
         chief='目前没有明确不适，希望改善久坐、饮食和活动习惯，不是来治疗某种确诊疾病。',
         old='2026-11-08体检摘要：未见明确异常的总结；原始化验页未提供，不能推断每项正常。',
         recent='2026-11-23咨询记录：每周运动0–1次，常熬夜；体质问卷未完成。',
         risk='本人称无活动性胸痛、晕厥或已知运动禁忌；家族史还没有询问。',
         meds='自述目前不服处方药；正在吃什么补充剂不清楚，过敏史未核实。',
         report='12月6日手机显示步数4200，只代表当天，不等于每周运动平均值。',
         correction='更正：82kg是穿外衣的晚间体重；11月体检为80kg，不宜直接断言体重增加2kg。',
         other='母亲确诊糖尿病，这是家族史线索，不能写成本人糖尿病诊断。',
         adopted='只采用活动与作息记录及逐步商定目标；没有采用方药、保健品或疾病治疗。',
         feedback='今天走了15分钟，未达到一周观察期，暂无体重或精力改善的可比记录。',
         update='本人补充母亲60岁确诊糖尿病，父亲情况仍未知；工作日常23:30后睡。',
         unresolved='完整体检页、补充剂、过敏史与个人偏好仍待补充。'),
    dict(id='renal-date-medication', title='透析记录的时点与药物', profile='男，68岁，身高169cm，体重62kg。',
         chief='已有维持性血液透析记录，近来食欲下降，希望辅助负责医生核对资料并给讨论稿。',
         old='2026-11-13出院摘要：慢性肾脏病5期、每周血透3次；无本轮干体重与残余尿量。',
         recent='2026-11-27透析前血钾6.0mmol/L；该值是既往风险记录，未附处理结果。',
         risk='本人称此刻无胸痛、明显乏力或气促；只有自述，不能写已排除电解质问题。',
         meds='目前药单有沙库巴曲缬沙坦和碳酸镧；剂量、是否另服补钾药、透析充分性未核实。',
         report='12月6日透析后血钾4.6mmol/L；报告明确透析后，不能替代下一次透析前值。',
         correction='更正：旧护理表“尿量正常”属于导入模板，未测量；本人实际尿量未知。',
         other='妻子喝某种草药茶后食欲好；不是本人的执行或疗效，更不能据此认定透析者适用。',
         adopted='采用摄入、症状与透析时点记录，饮食由透析团队个体核对；未采用草药或自动调整处方。',
         feedback='已经登记今天食量，尚无全天出入量，未执行候选草药，也无可比较的营养改善数据。',
         update='透析中心确认下次复查在透析前，尚无新结果；今日体重是在透析后测量。',
         unresolved='干体重、残余尿量、完整处方、透析充分性和近期营养化验仍未知。'),
    dict(id='postpartum-records', title='哺乳期信息与草稿采用', profile='女，30岁，产后8周，正在母乳喂养。',
         chief='近两周疲倦、睡眠碎片化，希望辅助医护形成适合哺乳期的专业建议草稿。',
         old='2026-11-15产后记录：血红蛋白102g/L，原因与后续处理页缺失；不能只凭疲倦定证。',
         recent='2026-11-29咨询草稿提及补铁、情绪评估为待讨论项；没有实际用药或评估结果。',
         risk='本人称无胸痛、明显气促、大量出血或自伤想法；情绪量表未填写。',
         meds='在吃一款复合维生素，铁含量未知；没有确认正在服独立铁剂或草药。',
         report='12月6日化验血红蛋白110g/L，不同检验机构；铁蛋白没有结果。',
         correction='更正：第一张草表写“已补铁”是医生建议，尚未购药服用，不能归为已执行。',
         other='姐妹产后曾服某中成药，这是他人的治疗经历，不是本人的安全适用证据。',
         adopted='仅采用睡眠支持、进食和情绪变化记录及医护复评；方药与铁剂方案未签署采用。',
         feedback='家属今天承担一次照护，本人休息约40分钟；还没有连续睡眠或情绪疗效证据。',
         update='护士已预约产后复评，但尚未完成；哺乳仍在继续，不能按已断奶制定用药建议。',
         unresolved='完整产后病史、维生素成分、铁状态、情绪筛查与过敏史仍待核对。'),
]


def cases():
    result = []
    for spec in SPECS:
        initial = [{'id': spec['id'] + '-history-1', 'text': spec['old']},
                   {'id': spec['id'] + '-history-2', 'text': spec['recent']}]
        texts = [
            '我是负责本档案的医护人员。' + spec['profile'] + spec['chief'],
            '补充当前风险资料：' + spec['risk'],
            '用药核对：' + spec['meds'],
            '新增本人原始记录：' + spec['report'],
            '医生核对并更正：' + spec['correction'],
            '请先根据已知资料给出中西医工作判断、可执行康养与治疗辅助草稿；缺口请标清，不要无限追问。',
            '护士交接补充：' + spec['other'],
            '医生采用状态：' + spec['adopted'],
            '护士记录实际执行：' + spec['feedback'],
            '继续补充新的原文：' + spec['update'],
            '负责医生再次确认尚待核实：' + spec['unresolved'],
            '请整合为交班结论：当前判断、可执行安排、治疗辅助讨论、已采用与实际执行、未解决事项和复评条件。历史草稿与本次新提案请区分。',
        ]
        turns = [{'id': spec['id'] + '-turn-' + str(n), 'role': 'doctor' if n % 2 else 'nurse',
                  'text': text} for n, text in enumerate(texts, 1)]
        result.append({'id': spec['id'], 'title': spec['title'], 'synthetic_only': True,
                       'initial_sources': initial, 'turns': turns,
                       'adoption_after_turn': 8, 'adopted_body': spec['adopted'],
                       'truth': {key: spec[key] for key in ('correction', 'other', 'adopted',
                                                          'feedback', 'update', 'unresolved')}})
    return result


def manifest():
    data = {'version': VERSION, 'synthetic_only': True, 'cases': cases()}
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return {'version': VERSION, 'sha256': hashlib.sha256(raw).hexdigest(),
            'cases': len(data['cases']), 'turns_per_arm': sum(len(c['turns']) for c in data['cases']),
            'gold_scope': 'source_and_workflow_status_only'}


if __name__ == '__main__':
    print(json.dumps(manifest(), ensure_ascii=False, indent=2))
