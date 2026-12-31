#!/usr/bin/env python3
"""Deterministic local protocol fixture for isolated cloud E2E browser testing.

Never forwards requests to real model providers. Only serves synthetic model IDs.
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4


WELLNESS_TEXT = """## 【纯虚构流式验收样本】中西医分析与康养／治疗辅助候选

> 仅供医护审阅与软件端到端验收，不代表已采用或已执行处方。

### 一、证据核对与时间线
- **已记录本次资料**：入睡困难约 3 周（23:30 上床，约 60 分钟入睡，夜醒 2 次），下午饮用咖啡；若存在迁入历史档案，已结合既往康养与诊断原文对照，不将旧模型草稿视为已确认事实。
- **明确保留未知项**：当前舌象、脉诊尚未现场采集（**保留未知，不作正常／阴性推定**）；药物过敏史与完整既往用药清单待核实。

### 二、中西医诊断与鉴别候选
1. **中医辨证参考**：心脾两虚兼肝郁化火候选（需结合后续舌脉四诊合参复核）。
2. **西医鉴别方向**：短期失眠障碍候选；需结合家属提及的夜间打鼾线索排查睡眠呼吸暂停（OSA）风险，未做多导睡眠监测前不予排除。

### 三、可执行康养安排候选（待医生审阅采用）
- **作息与饮品调整**：咖啡因摄入截止时间提前至 12:00 前；固定 06:30 起床节律，睡前 45 分钟停止刷手机。
- **中医非药物外治候选**：睡前温水足浴（38–40℃，15 分钟，注意皮肤温度耐受），配合神门、三阴交轻柔按揉各 2 分钟。

### 四、治疗辅助候选与复评条件
- **方药思路参考（仅医生审阅候选）**：归脾汤合酸枣仁汤加减方向参考；**在核实完整用药清单、肝肾功能及当面舌脉前，不直接出具具体克数执行处方**。
- **跟进与升级指征**：建议 3–7 日跟进记录实际执行情况与夜醒次数；若确认存在夜间憋醒、晨起头痛或日间嗜睡加重，优先转睡眠专科评估。"""

INTAKE_TEXT = """## 【纯虚构流式验收样本】本次会话新增与更正资料记录草稿

### 一、本次报告信息（按报告属性记录）
- **主诉与近期变化**：客户自述近三周入睡慢、夜醒两次；已尝试将咖啡改至上午饮用，连续三晚仍入睡较慢（属主观报告，不等同已验证疗效）。
- **护理与协作补充**：结合当前会话医护补充记录整理，保留原始报告时间与报告人身份。

### 二、更正与边界保留
- **未知与待核实项**：现场舌照、脉诊暂缺（保持未知）；过敏史与既往完整处方清单尚未完成医疗核验（不记为“无过敏”）。
- **说明**：本记录仅汇总已报告资料供医护核对，不新增诊疗建议。"""

CONVERSATION_TEXT = """【纯虚构流式验收样本】已结合当前档案资料与既有工作流状态完成梳理：

1. **状态区分**：当前讨论内容属于**临床辅助分析候选**；是否转化为正式采用方案由主治医师审阅确认，实际是否执行及后续主观变化以责任护士或随访记录为准。
2. **信息缺口保留**：目前舌象、脉象及过敏史核验仍为**未知状态**，建议下次当面随访时优先补齐四诊记录与用药核对。
3. **下一步配合**：如需形成可审阅文书，可点击上方「生成完整方案」或「整理本次记录」，系统将在同一会话流式输出供直接审阅修订。"""

FOCUSED_GUIDANCE_TEXT = (
    "【纯虚构流式验收样本】已结合刚录入的首次采集资料梳理主诉与基本情况，目前自述无所列急症表现，暂按睡眠与作息调理方向跟进。\n\n"
    "为进一步辅助辨证，请补充：近两周通常几点上床、每晚实际约能睡几小时？目前舌象（舌质、苔色）与平时怕冷或易出汗情况如何？"
)


def build_reply_text(payload: dict, latest_user: str, has_tool_output: bool) -> str:
    full_text = json.dumps(payload.get('messages', []), ensure_ascii=False)
    if has_tool_output:
        return (
            "## 【纯虚构流式验收样本】结合原生历史工具读取结果的综合方案\n\n"
            "已通过 `read_care_archive_history` 读取本档案迁入历史原文（保留原生成日期与未确认/历史状态）：\n"
            "- **历史脉络对照**：已核对迁入的 `SYNTH_LEGACY_DIAGNOSIS`、`SYNTH_LEGACY_WELLNESS` 与 `SYNTH_LEGACY_TREATMENT` 原文，仅作既往基线参考。\n"
            "- **本次康养与治疗辅助候选**：延续睡眠节律管理，待补齐当前舌脉后再由医生审阅决定是否采用新版方案。"
        )
    if '当前任务：intake' in full_text or '整理本次新增或更正的资料' in latest_user:
        return INTAKE_TEXT
    if '当前任务：wellness' in full_text or '生成完整的中西医诊断与鉴别' in latest_user or '完整方案' in latest_user:
        return WELLNESS_TEXT
    if '已完成首次资料收集' in latest_user or '引导关键问诊' in latest_user:
        return FOCUSED_GUIDANCE_TEXT
    return CONVERSATION_TEXT


def split_chunks(text: str, parts: int = 8) -> list[str]:
    size = max(1, (len(text) + parts - 1) // parts)
    return [text[i:i + size] for i in range(0, len(text), size)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=28192)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    captures = args.root / 'provider-captures'
    captures.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *log_args):
            pass

        def reply(self, value, status=200):
            body = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply({
                'object': 'list',
                'data': [{'id': 'eval-context-model', 'object': 'model', 'owned_by': 'synthetic'}]
            })

        def do_POST(self):
            length = int(self.headers.get('Content-Length', '0'))
            if length > 8 * 1024 * 1024:
                return self.reply({'error': 'fixture payload limit'}, 413)
            value = json.loads(self.rfile.read(length))
            identifier = str(uuid4())
            assert value.get('model') in ('eval-context-model', 'synthetic-embedding'), (
                f"Fixture never accepts a live model: {value.get('model')}"
            )
            with lock:
                path = captures / (identifier + '.json')
                path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

            if self.path.endswith('/embeddings'):
                texts = value.get('input', [])
                texts = [texts] if isinstance(texts, str) else texts
                return self.reply({
                    'object': 'list',
                    'data': [{'index': i, 'embedding': [0.1] * 8, 'object': 'embedding'} for i, _ in enumerate(texts)],
                    'usage': {'prompt_tokens': 17, 'total_tokens': 17}
                })

            messages = value.get('messages', [])
            latest_user = next(
                (str(m.get('content', '')) for m in reversed(messages) if m.get('role') == 'user'),
                ''
            )
            has_tool_output = bool(messages and messages[-1].get('role') == 'tool')
            if 'SYNTH_STREAM_ERROR' in latest_user:
                return self.reply({'error': {'message': 'synthetic upstream interruption'}}, 502)
            counters = {
                'prompt_tokens': 1840,
                'completion_tokens': 420,
                'total_tokens': 2260,
                'prompt_tokens_details': {'cached_tokens': 640},
                'completion_tokens_details': {'reasoning_tokens': 96},
            }

            if not value.get('stream'):
                text = build_reply_text(value, latest_user, has_tool_output)
                return self.reply({
                    'id': identifier,
                    'object': 'chat.completion',
                    'model': value['model'],
                    'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}],
                    'usage': counters
                })

            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('x-request-id', identifier)
            self.end_headers()

            try:
                if 'SYNTH_STREAM_TOOL_HISTORY' in latest_user and not has_tool_output and value.get('tools'):
                    call_id = 'call_' + uuid4().hex[:12]
                    tool_chunk = {
                        'id': identifier,
                        'model': value['model'],
                        'choices': [{
                            'index': 0,
                            'delta': {
                                'role': 'assistant',
                                'tool_calls': [{
                                    'index': 0,
                                    'id': call_id,
                                    'type': 'function',
                                    'function': {
                                        'name': 'read_care_archive_history',
                                        'arguments': json.dumps({'section': 'manifest'})
                                    }
                                }]
                            },
                            'finish_reason': None
                        }]
                    }
                    self.wfile.write(('data: ' + json.dumps(tool_chunk) + '\n\n').encode('utf-8'))
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier,
                        'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'tool_calls'}]
                    }) + '\n\n').encode('utf-8'))
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier, 'choices': [], 'usage': counters
                    }) + '\n\n').encode('utf-8'))
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                    return

                if 'SYNTH_STREAM_CUTOFF' in latest_user:
                    partial = '【纯虚构流式验收 · 截断测试】此回复模拟达到输出上限被截断，未完成全部辨证与风险说明……'
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier,
                        'model': value['model'],
                        'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': partial}, 'finish_reason': None}]
                    }, ensure_ascii=False) + '\n\n').encode('utf-8'))
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier,
                        'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'length'}]
                    }) + '\n\n').encode('utf-8'))
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier, 'choices': [], 'usage': counters
                    }) + '\n\n').encode('utf-8'))
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                    return

                text = build_reply_text(value, latest_user, has_tool_output)
                delay = 0.65 if 'SYNTH_STREAM_HOLD' in latest_user else 0.08
                for idx, chunk in enumerate(split_chunks(text, parts=8)):
                    delta = {'content': chunk}
                    if idx == 0:
                        delta['role'] = 'assistant'
                    self.wfile.write(('data: ' + json.dumps({
                        'id': identifier,
                        'model': value['model'],
                        'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]
                    }, ensure_ascii=False) + '\n\n').encode('utf-8'))
                    self.wfile.flush()
                    time.sleep(delay)

                for item in (
                    {'id': identifier, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]},
                    {'id': identifier, 'choices': [], 'usage': counters},
                ):
                    self.wfile.write(('data: ' + json.dumps(item) + '\n\n').encode('utf-8'))
                self.wfile.write(b'data: [DONE]\n\n')
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    print(f'Mock Care provider listening on http://{args.bind}:{args.port}', flush=True)
    ThreadingHTTPServer((args.bind, args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
