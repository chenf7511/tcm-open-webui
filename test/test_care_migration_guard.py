import copy,importlib.util,json,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('migration_guard',Path(__file__).resolve().parents[1]/'deploy/care_migration_guard.py')
guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)


class MigrationProtectionTest(unittest.TestCase):
    def setUp(self):
        self.before={name:{} for name in guard.TABLES}
        self.before['customer_care_state']['r']={'resident_id':'r','revision':2,'intake':json.dumps({'manual':{'value':'native correction'},'source':{'value':'old','source_case_id':'s'}})}
    def test_source_may_update_its_own_fields(self):
        after=copy.deepcopy(self.before);after['customer_care_state']['r']['intake']=json.dumps({'manual':{'value':'native correction'},'source':{'value':'new','source_case_id':'s'}})
        after['customer_care_state']['r']['revision']=3
        self.assertTrue(guard.verify(self.before,after,{'r':'s'}))
    def test_native_intake_may_not_be_overwritten(self):
        after=copy.deepcopy(self.before);after['customer_care_state']['r']['intake']=json.dumps({'manual':{'value':'overwritten'}})
        with self.assertRaises(AssertionError):guard.verify(self.before,after,{'r':'s'})
    def test_adopted_plan_and_messages_are_immutable_to_import(self):
        for table in ['customer_care_document','chat_message']:
            before=copy.deepcopy(self.before);before[table]['native']={'id':'native','body':'confirmed version'}
            after=copy.deepcopy(before);after[table]['native']['body']='changed'
            with self.assertRaises(AssertionError):guard.verify(before,after,{'r':'s'})
    def test_explicit_manual_clear_is_not_restored(self):
        self.before['customer_care_document']['clear']={'id':'clear','resident_id':'r','kind':'intake_record','source':json.dumps({'cleared_fields':['cleared']})}
        after=copy.deepcopy(self.before);intake=json.loads(after['customer_care_state']['r']['intake']);intake['cleared']={'value':'source value','source_case_id':'s'}
        after['customer_care_state']['r']['intake']=json.dumps(intake)
        with self.assertRaises(AssertionError):guard.verify(self.before,after,{'r':'s'})
    def test_source_withdrawal_cannot_erase_native_attachment_text(self):
        self.before['file']['file']={'id':'file','data':json.dumps({'content':'native correction'}),'meta':json.dumps({'source':'legacy_original','legacy_source_case_id':'s','legacy_active':True})}
        after=copy.deepcopy(self.before)
        after['file']['file']['meta']=json.dumps({'source':'legacy_original','legacy_source_case_id':'s','legacy_active':False})
        self.assertTrue(guard.verify(self.before,after,{'r':'s'}))
        after['file']['file']['data']=json.dumps({'content':'source withdrawal notice'})
        with self.assertRaises(AssertionError):guard.verify(self.before,after,{'r':'s'})


if __name__=='__main__':unittest.main()
