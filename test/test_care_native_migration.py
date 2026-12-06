import gzip,hashlib,importlib.util,json,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parents[1]


def module(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts/care-migration'/name)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value


native=module('import_native_accounts.py')
export=module('export_retained_history.py')
knowledge=module('build_retained_knowledge.py')


class NativeMigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.db=sqlite3.connect(self.root/'history.sqlite');export.create_schema(self.db)
    def tearDown(self):self.db.close();self.temp.cleanup()
    def put(self,kind,identifier,value,parent=''):
        raw=json.dumps(value).encode()
        self.db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',(kind,identifier,parent,'','','',hashlib.sha256(raw).hexdigest(),len(raw),gzip.compress(raw)));self.db.commit()
    def user(self,identifier):self.put('tcm_users',identifier,{'user_id':identifier,'data':{'status':'active','role':'patient'}})
    def profile(self,identifier,number,name='同名合成医生'):
        self.put('tcm_doctor_access_requests',identifier,{'user_id':identifier,'data':{'user_id':identifier,'status':'approved','name':name,'mobile':number}})
        self.put('tcm_doctor_approvals',identifier,{'user_id':identifier})
    def test_same_name_is_never_an_identity_key(self):
        for identifier,phone in [('a','13900000101'),('b','13900000102')]:self.user(identifier);self.profile(identifier,phone)
        plan=native.plan(self.root)
        self.assertEqual(len(plan),2);self.assertEqual({r['principal'] for r in plan},{'a','b'})
    def test_proven_alias_maps_to_one_canonical_account(self):
        self.user('canonical');self.user('alias');self.profile('alias','13900000101')
        self.put('tcm_account_identities','link',{'provider':'wechat','subject':'synthetic','legacy_user_id':'alias','principal_id':'canonical','status':'active'})
        plan=native.plan(self.root)
        self.assertEqual(len(plan),1);self.assertEqual(plan[0]['aliases'],['alias','canonical'])
    def test_conflicting_phone_does_not_choose_a_person(self):
        for identifier in ['a','b']:self.user(identifier);self.profile(identifier,'13900000101')
        with self.assertRaises(ValueError):native.plan(self.root)
    def test_patient_without_professional_approval_is_retained_without_professional_access(self):
        self.user('patient-only');self.assertEqual(native.plan(self.root),[])
    def test_rejected_applicant_preserves_reason_and_resubmission_path(self):
        mobile='13900000101';identifier='phone:'+hashlib.sha256(('tcm-phone-login:'+mobile).encode()).hexdigest()
        self.user(identifier)
        self.put('tcm_doctor_access_requests','rejected',{'user_id':identifier,'data':{'user_id':identifier,'status':'rejected','mobile':mobile,'decision_note':'合成待补资料'}})
        account=native.plan(self.root)[0]
        self.assertEqual(len(account['phones']),1)
        self.assertEqual(native.application_decision(account,True),('rejected','合成待补资料'))
    def test_published_knowledge_requires_original_active_professional_policy(self):
        for identifier,audience,status in [('yes',['professional'],'active'),('private',[],'active'),('off',['professional'],'disabled')]:
            self.put('tcm_knowledge_access_policies',identifier,{'id':identifier,'code':identifier,'audiences':audience,'status':status})
        for identifier,policy,status in [('allowed','yes','published'),('draft','yes','review_pending'),('private','private','published'),('off','off','published')]:
            self.put('tcm_knowledge_items_v2',identifier,{'id':identifier,'title':'合成知识','summary':'Synthetic only','current_version_id':identifier+'v','current_fingerprint':'fingerprint','access_policy_id':policy,'status':status,'updated_at':'2026-12-05'})
            self.put('tcm_knowledge_item_versions',identifier+'v',{'id':identifier+'v','item_id':identifier})
            self.put('tcm_knowledge_content_blocks',identifier+'b',{'id':identifier+'b','position':0,'name':'正文','block_type':'text','content':'Fictional reference'},identifier+'v')
        knowledge.build(self.root)
        with closing(sqlite3.connect(self.root/'knowledge.sqlite')) as db:
            self.assertEqual(db.execute('SELECT id FROM knowledge').fetchall(),[('allowed',)])
    def test_v1_visibility_is_doctor_or_all_without_broadening_patient_library(self):
        for audience in ['all','doctor','patient']:
            self.put('tcm_knowledge_items',audience,{'id':audience,'audience':audience,'updated_at':'2026','data':{'title':'合成参考','content':'Fictional only'}})
        knowledge.build(self.root)
        with closing(sqlite3.connect(self.root/'knowledge.sqlite')) as db:
            self.assertEqual({r[0] for r in db.execute('SELECT id FROM knowledge')},{'v1:all','v1:doctor'})


if __name__=='__main__':unittest.main()
