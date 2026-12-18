"""Completed native text is the source of reviewable drafts, not another generation."""
import unittest
from fastapi import HTTPException
from open_webui.utils.care_streaming import complete_reply, document_id, task_kind


class StreamResults(unittest.TestCase):
    def test_partial_and_failed_text_never_becomes_reviewable(self):
        reply = {'id': 'reply', 'role': 'assistant', 'done': True, 'content': '已有正文'}
        self.assertTrue(complete_reply(reply))
        for extra in ({'done': False}, {'error': {'content': 'upstream stopped'}},
                      {'meta': {'care_generation': {'status': 'interrupted'}}},
                      {'output': [{'type': 'message', 'status': 'incomplete'}]},
                      {'content': ' '}, {'meta': {'source': 'scheduled_followup'}}):
            with self.subTest(extra=extra):
                self.assertFalse(complete_reply({**reply, **extra}))

    def test_missing_usage_receipt_is_not_a_missing_clinical_reply(self):
        self.assertTrue(complete_reply({'role': 'assistant', 'done': True, 'content': '完整正文',
            'usage': {'incomplete': True},
            'output': [{'type': 'message', 'status': 'completed'}]}))

    def test_selection_identity_is_message_and_task_scoped(self):
        first = document_id('one', 'wellness', resident_id='archive-a')
        self.assertEqual(first, document_id('one', 'wellness', resident_id='archive-a'))
        self.assertNotEqual(first, document_id('one', 'intake', resident_id='archive-a'))
        self.assertNotEqual(first, document_id('two', 'wellness', resident_id='archive-a'))
        self.assertNotEqual(first, document_id('one', 'wellness', resident_id='archive-b'))

    def test_task_is_explicit_and_cannot_be_forged_as_a_generation_status(self):
        self.assertEqual(task_kind(None), 'conversation')
        for value in ('conversation', 'intake', 'wellness'):
            self.assertEqual(task_kind(value), value)
        for value in ({'adopted': True}, 'adopted', 'guidance', False):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                task_kind(value)


if __name__ == '__main__':
    unittest.main()
