"""Cross-module history provenance and adoption gates; fictional sources only."""
import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from open_webui.utils import care_context_budget as budget


PATH=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/customer_care.py'
tree=ast.parse(PATH.read_text(encoding='utf-8'))
names={'digest','material_fingerprint','material_is_current','conversation_digest'}
nodes=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
subject={'hashlib':hashlib,'json':json}
exec(compile(ast.Module(nodes,type_ignores=[]),str(PATH),'exec'),subject)


class MaterialHistoryIntegration(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{'CARE_CONTEXT_BUDGET_POLICY':'v1','CARE_CONTEXT_HOSPITAL_IDS':'fictional-hospital'})
        self.env.start()
        self.hospital={'effective_knowledge':[{'id':'method','version':1,'body':'approved original'}],
                       'related_case_reports':[{'id':'other-a','body':'other client original'}]}
        # More than 24 human reports: the former last-24 digest cannot prove
        # equivalence of an early correction, author or original attachment.
        self.messages=[{'id':str(i),'role':'user' if i%2==0 else 'assistant',
            'content':'fictional original '+str(i),'user_id':'doctor-a','timestamp':1796500000+i,
            'files':[]} for i in range(70)]
        metadata={'care_budget_scope':self.scope(self.hospital)}
        budget.guard_checkpoints(self.messages,metadata)
        self.messages[64]['contextSummary']='Fictional derived summary of earlier originals'
        self.messages[64]['contextSummaryProvenance']=budget.summary_provenance(
            self.messages[64],self.messages[64]['contextSummary'],metadata)

    def tearDown(self):self.env.stop()

    def scope(self,hospital):
        return budget.clinical_scope('fictional-hospital','fictional-client',summary='',revision=1,
            intake={},notes=[],plan={},feedback=[],hospital=hospital,legacy=[],attachments=[],prompt={'version':'v8'})

    def source(self,messages=None,hospital=None):
        messages=self.messages if messages is None else messages
        hospital=self.hospital if hospital is None else hospital
        scope=self.scope(hospital)
        view=budget.clinical_history_view(messages,{'care_budget_scope':scope})
        ids=set(view.pop('selected_message_ids'));summary=view.pop('conversation_summary')
        source={'hospital':copy.deepcopy(hospital),'context_scope':scope,
            'reported_intake':{},'intake_revision':1,
            'conversation_digest':subject['conversation_digest'](messages),
            'conversation_material_digest':budget.clinical_conversation_digest(messages),
            'recent_conversation':[{'id':m['id'],'role':m['role'],'content':m['content']} for m in messages if m['id'] in ids],
            'history_scope':view,'conversation_summary':summary,'earlier_report_references':[]}
        source['material_digest']=subject['material_fingerprint'](source)
        return source

    def test_other_archive_change_keeps_valid_checkpoint_and_document_adoptable(self):
        frozen=self.source();changed=copy.deepcopy(self.hospital)
        changed['related_case_reports']=[{'id':'other-b','body':'unrelated updated report'}]
        current=self.source(hospital=changed)
        self.assertEqual(current['context_scope'],frozen['context_scope'])
        self.assertEqual(current['history_scope']['summary_checkpoint_message_id'],'64')
        self.assertEqual(current['recent_conversation'],frozen['recent_conversation'])
        self.assertEqual(current['conversation_summary'],frozen['conversation_summary'])
        self.assertTrue(subject['material_is_current'](frozen,current,'legacy-input'))

    def test_early_original_correction_stays_invalid_even_beyond_old_window(self):
        frozen=self.source()
        for key,value in [('content','corrected early fact'),('user_id','nurse-b'),('timestamp',1796490000),
                          ('files',[{'id':'changed-original'}]),
                          ('output',[{'type':'message','content':[{'type':'output_text','text':'changed original result'}]}])]:
            with self.subTest(key=key):
                messages=copy.deepcopy(self.messages);messages[0][key]=value
                current=self.source(messages=messages)
                self.assertEqual(current['conversation_digest'],frozen['conversation_digest'])
                self.assertNotEqual(current['conversation_material_digest'],frozen['conversation_material_digest'])
                self.assertIsNone(current['conversation_summary'])
                self.assertFalse(subject['material_is_current'](frozen,current,'legacy-input'))

    def test_published_hospital_method_change_still_invalidates(self):
        frozen=self.source();changed=copy.deepcopy(self.hospital)
        changed['effective_knowledge'][0].update(version=2,body='updated approved original')
        current=self.source(hospital=changed)
        self.assertNotEqual(current['context_scope'],frozen['context_scope'])
        self.assertIsNone(current['conversation_summary'])
        self.assertFalse(subject['material_is_current'](frozen,current,'legacy-input'))

    def test_derived_checkpoint_or_usage_change_cannot_invent_new_originals(self):
        frozen=self.source();messages=copy.deepcopy(self.messages)
        messages[0]['usage']={'total_tokens':999}
        messages[64]['contextSummary']='Changed derived text without valid provenance'
        current=self.source(messages=messages)
        self.assertIsNone(current['conversation_summary'])
        self.assertEqual(current['conversation_material_digest'],frozen['conversation_material_digest'])
        self.assertTrue(subject['material_is_current'](frozen,current,'legacy-input'))

    def test_legacy_documents_do_not_infer_unproven_summary_equivalence(self):
        frozen=self.source();frozen.pop('conversation_material_digest')
        current=self.source()
        self.assertTrue(subject['material_is_current'](frozen,current,'legacy-input'))
        current['recent_conversation']=current['recent_conversation'][1:]
        current['conversation_summary']='Different historical navigation with no full-source proof'
        self.assertFalse(subject['material_is_current'](frozen,current,'legacy-input'))


if __name__=='__main__':unittest.main()
