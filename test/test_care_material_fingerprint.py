"""Clinical adoption tolerates reference-search changes, never changed facts."""
import ast
import copy
import hashlib
import json
import unittest
from pathlib import Path

path=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/customer_care.py'
tree=ast.parse(path.read_text(encoding='utf-8'))
selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('digest','material_fingerprint','material_is_current')]
subject={'hashlib':hashlib,'json':json}
exec(compile(ast.Module(selected,type_ignores=[]),str(path),'exec'),subject)


class MaterialTest(unittest.TestCase):
    def fixture(self):
        return {'reported_intake':{'allergies':{'state':'unknown'}},'intake_revision':3,
            'hospital':{'effective_knowledge':[{'version':1,'body':'approved method'}],'related_case_reports':[{'id':'other-a'}]},
            'context_scope':{'source_version':'derived-including-other-a'},
            'conversation_digest':'unchanged-own-conversation','recent_conversation':[{'id':'own','content':'own facts'}],
            'care_prompt_contract':{'version':'v8'},'legacy_sources':[]}

    def test_concurrent_other_case_does_not_invalidate_frozen_document(self):
        frozen=self.fixture();current=copy.deepcopy(frozen)
        # This reproduces the actual HTTP failure, including the nested hash.
        frozen['material_digest']='old-v1-digest-containing-derived-scope'
        frozen['queue_request_id']='old-job';frozen['accepted_input_digest']='old-input'
        current['hospital']['related_case_reports']=[{'id':'other-b'}]
        current['context_scope']['source_version']='derived-including-other-b'
        self.assertTrue(subject['material_is_current'](frozen,current,'old-input'))

    def test_real_clinical_source_and_approved_method_changes_still_invalidate(self):
        frozen=self.fixture();frozen['material_digest']='old-v1'
        for field,value in [('reported_intake',{'allergies':{'state':'reported','value':'none'}}),
            ('intake_revision',4),('conversation_digest','new-message'),('legacy_sources',[{'revision':2}]),
            ('care_prompt_contract',{'version':'v9'})]:
            current=copy.deepcopy(frozen);current[field]=value
            self.assertFalse(subject['material_is_current'](frozen,current,'old'))
        current=copy.deepcopy(frozen);current['hospital']['effective_knowledge'][0]['version']=2
        self.assertFalse(subject['material_is_current'](frozen,current,'old'))

    def test_pre_material_documents_retain_legacy_comparison(self):
        current=self.fixture()
        self.assertTrue(subject['material_is_current']({},current,subject['digest'](current)))
        self.assertFalse(subject['material_is_current']({},current,'wrong'))


if __name__=='__main__':unittest.main()
