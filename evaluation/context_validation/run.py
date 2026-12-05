"""Offline synthetic source replay and optional installed-LangMem behavior probe.

No credentials, models, databases, SMS, or clinical records are accessed.
"""
import argparse
import ast
import asyncio
import importlib
import importlib.metadata
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'test')]
package = ModuleType('open_webui')
package.__path__ = [str(ROOT / 'backend/open_webui')]
with patch.dict(sys.modules, {'open_webui': package}):
    context = importlib.import_module('open_webui.utils.care_context')
from context_synthetic_cases import source_rows


def baseline(rows, budget=35000):
    """Execute the existing selector AST verbatim, without importing its DB layer."""
    tree = ast.parse((ROOT / 'backend/open_webui/utils/care_legacy.py').read_text(encoding='utf-8'))
    function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'legacy_context')
    db_block = next(n for n in function.body if isinstance(n, ast.AsyncWith))
    start = next(i for i, n in enumerate(db_block.body) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == 'result' for t in n.targets))
    # The opt-in branch precedes the old selector. Keep only result/loop/return.
    wrapper = ast.parse('async def original(rows, budget):\n pass').body[0]
    wrapper.body = db_block.body[start:]
    namespace = {'canonical': context.canonical}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[wrapper], type_ignores=[])), '<original-selector>', 'exec'), namespace)
    return asyncio.run(namespace['original']([SimpleNamespace(**r) for r in rows], budget))


def source_replay(meter):
    report = []
    for name, kwargs in [('large_operational_cache', {}), ('small_archive', {'job_size': 0}),
                         ('long_original_document', {'plan_size': 5000})]:
        rows = source_rows(**kwargs)
        old = baseline(rows)
        selected, manifest = context.assemble_legacy_context(rows, resident_id='synthetic-client',
            hospital_id='synthetic-hospital', meter=meter)
        markers = ('合成历史诊断原文', '合成康养原文', '合成治疗辅助原文')
        old_text = context.canonical(old)
        new_text = context.canonical(selected['sources'])
        report.append({'case': name, 'original_selector': {'estimated_tokens': meter.count(old),
            'document_markers_present': [m in old_text for m in markers]},
            'source_policy': {'estimated_tokens': meter.count(selected),
            'document_markers_present': [m in new_text for m in markers],
            'full_sources': manifest['full_sources'], 'index_only_sources': manifest['index_only_sources'],
            'soft_budget_exceeded': manifest['soft_budget_exceeded']}})
    return {'measurement': meter.name, 'supplier_usage': False, 'cases': report}


def langmem_probe():
    """Test actual library selection with a recording model substitute, not LLM quality."""
    try:
        from langmem.short_term import summarize_messages
        from langchain_core.messages import HumanMessage, AIMessage
        from langchain_core.runnables import RunnableLambda
    except ImportError as error:
        return {'status': 'not_run', 'reason': type(error).__name__}
    captured = []
    def record(prompt):
        text = str(prompt)
        captured.append(text)
        return AIMessage(content='合成摘要替身，不代表医学摘要质量')
    messages = [HumanMessage(id='old', content='CRITICAL_OLD_MARKER ' + 'a' * 300),
                AIMessage(id='middle', content='b' * 20),
                HumanMessage(id='recent', content='RECENT_MARKER ' + 'c' * 40),
                AIMessage(id='last', content='d' * 20), HumanMessage(id='tail', content='new')]
    result = summarize_messages(messages, running_summary=None, model=RunnableLambda(record),
        max_tokens=140, max_tokens_before_summary=400, max_summary_tokens=20,
        token_counter=lambda ms: sum(len(str(m.content)) for m in ms))
    return {'status': 'behavior_probe_only', 'langmem_version': importlib.metadata.version('langmem'),
            'langchain_core_version': importlib.metadata.version('langchain-core'),
            'counter': 'characters_for_deterministic_boundary_probe', 'real_model_calls': 0,
            'summary_model_saw_old_marker': any('CRITICAL_OLD_MARKER' in text for text in captured),
            'old_id_marked_summarized': bool(result.running_summary and 'old' in result.running_summary.summarized_message_ids),
            'model_calls': len(captured)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--counter', choices=('bytes', 'cl100k_base'), default='bytes')
    parser.add_argument('--probe-langmem', action='store_true')
    args = parser.parse_args()
    meter = context.TokenMeter()
    if args.counter == 'cl100k_base':
        import tiktoken
        encoding = tiktoken.get_encoding('cl100k_base')
        meter = context.TokenMeter(lambda text: len(encoding.encode(text, disallowed_special=())), 'cl100k_base_estimate_not_deepseek_usage')
    output = {'synthetic_only': True, 'source_replay': source_replay(meter),
              'langmem': langmem_probe() if args.probe_langmem else {'status': 'not_requested'},
              'openviking': {'status': 'not_run', 'reason': 'Separate actual service required; SDK presence is not retrieval validation'},
              'clinical_quality_evaluation': 'not_run', 'real_model_calls': 0}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    main()
