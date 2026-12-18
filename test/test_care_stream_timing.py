"""Provider timing must distinguish protocol/usage from actual answer text."""
import json
import unittest
from open_webui.utils.care_trace import SSEEnd


class StreamTiming(unittest.TestCase):
    def test_split_unicode_frame_reasoning_and_answer_have_separate_times(self):
        now = [1.0]
        protocol = SSEEnd(clock=lambda: now[0])
        protocol.feed(b': heartbeat\n\n')
        now[0] = 2.0
        protocol.feed(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n')
        self.assertNotIn('first_content_at', protocol.timings)
        now[0] = 3.0
        frame = ('data: ' + json.dumps({'choices': [{'delta': {'reasoning_content': '概要'}}]},
                                      ensure_ascii=False) + '\n\n').encode()
        protocol.feed(frame[:35]); protocol.feed(frame[35:])
        self.assertEqual(protocol.timings['first_reasoning_at'], 3.0)
        now[0] = 5.0
        protocol.feed(b'data: {"usage":{"output_tokens":5}}\n\n')
        protocol.feed(('data: ' + json.dumps({'choices': [{'delta': {'content': '正式正文'}}]},
                                            ensure_ascii=False) + '\n\n').encode())
        now[0] = 8.0
        protocol.feed(b'data: {"choices":[{"delta":{"content":"more"}}]}\n\ndata: [DONE]\n\n')
        self.assertEqual(protocol.timings, {'first_chunk_at': 1.0, 'first_reasoning_at': 3.0, 'first_content_at': 5.0})
        self.assertTrue(protocol.done)

    def test_responses_text_and_completion(self):
        protocol = SSEEnd(clock=lambda: 7.0)
        protocol.feed(b'data: {"type":"response.output_text.delta","delta":"answer"}\n\n')
        protocol.feed(b'data: {"type":"response.completed"}\n\n')
        self.assertEqual(protocol.timings['first_content_at'], 7.0)
        self.assertTrue(protocol.done)


if __name__ == '__main__':
    unittest.main()
