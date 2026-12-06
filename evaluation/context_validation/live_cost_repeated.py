"""Repeated first/reuse workload; actual cache usage, never claimed forced cold."""
import argparse
import json
from pathlib import Path
from uuid import uuid4
import live_summary
import run as replay


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--real-model-synthetic-only',action='store_true',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();assert not args.output.exists()
    from open_webui.utils.care_context_budget import CLINICAL_SUMMARY_INSTRUCTIONS,clinical_summary,Meter
    from open_webui.utils.care_prompts import master_prompt
    live_summary.CALL_LOG=args.output.with_suffix('.calls.jsonl')
    history=[]
    for i in range(180):
        text='合成日常沟通，无新增实质事实，仅用于长期会话处理验证。'*14
        if i==0:text='2026-11-16：合成药甲5 mg每日一次；过敏未知，当时自述筛查阴性。'
        if i==90:text='2026-12-04医师更正：甲已停用，现为合成药乙2.5 mg每日一次；旧康养草稿撤回，未采用新方案。'
        if i==178:text='2026-12-05只反馈睡眠好转，没有新检验或本次风险筛查；过敏仍未知。'
        history.append({'id':'fixture-'+str(i),'role':'user' if i%2==0 else 'assistant','content':text,'timestamp':1794816000+i})
    meter=Meter();before=history[:-12];recent=history[-12:]
    question={'role':'user','content':'虚构资料核对：6句话以内整理现在合成用药、旧草稿状态、历史与本次风险筛查以及未知项。不新诊断、不治疗。'}
    wire=lambda rows:[{'role':m['role'],'content':m['content']} for m in rows]
    result={'synthetic_only':True,'usage_class':'development_test','repeats':3,'turns_per_variant':4,
        'cache_boundary':'Cannot force/clear supplier cache. Labels mean first request vs repeated identical request; actual cache tokens are reported.',
        'estimated_original_history_tokens':meter.count(history),'policy_soft_threshold':32000,'calls':[]}
    assert result['estimated_original_history_tokens']>32000
    def record(label,repeat,turn,response):
        result['calls'].append({'variant':label,'repeat':repeat,'turn':turn,**response})
        args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'variant':label,'repeat':repeat,'turn':turn,'usage':response.get('usage'),
                          'finish_reason':response['finish_reason'],'seconds':response['provider_seconds']}),flush=True)
        if response['finish_reason']!='stop':raise RuntimeError('Incomplete evaluation output')
    for repeat in range(3):
        nonce=uuid4().hex
        system={'role':'system','content':'SYNTHETIC workload '+nonce+'\n'+master_prompt()}
        summary=live_summary.call([{'role':'system','content':'SYNTHETIC summary '+nonce+'\n'+CLINICAL_SUMMARY_INSTRUCTIONS},
            {'role':'user','content':'用500字内交接。以下为原始合成消息：\n'+json.dumps(before,ensure_ascii=False)}],max_tokens=6000)
        record('summary_cost',repeat,0,summary)
        handover=clinical_summary(summary['text'],before)
        for turn in range(4):
            full=live_summary.call([system,*wire(history),question],max_tokens=3000)
            record('full_history',repeat,turn,full)
            hybrid=live_summary.call([{'role':'system','content':system['content']+'\n派生摘要及原话，不是确认事实：\n'+handover},
                                      *wire(recent),question],max_tokens=3000)
            record('reused_handover',repeat,turn,hybrid)
            for answer in (full['text'],hybrid['text']):
                assert '2.5' in answer and '未知' in answer and ('撤回' in answer or '撤销' in answer),answer
    totals={}
    for label in ('full_history','summary_cost','reused_handover'):
        rows=[r for r in result['calls'] if r['variant']==label]
        totals[label]={'calls':len(rows),'input_tokens':sum(r['usage']['prompt_tokens'] for r in rows),
            'output_tokens_including_reasoning':sum(r['usage']['completion_tokens'] for r in rows),
            'cached_input_tokens':sum((r['usage'].get('prompt_tokens_details') or {}).get('cached_tokens',0) for r in rows),
            'provider_seconds':sum(r['provider_seconds'] for r in rows)}
    result['totals']=totals
    result['all_hybrid_costs_include_summary']=True
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
