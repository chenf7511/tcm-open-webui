"""Reproduce original ChatGPT scope requests without importing an application DB."""
import ast,base64,copy,hashlib,re,secrets,sys,time,types,unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from fastapi import HTTPException


def subject():
    path=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_expert_oauth.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    names={'effective_scopes','allows_refresh','validate_authorize','issue_token','principal'}
    nodes=[n for n in tree.body if (isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in names)
        or (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SCOPES' for t in n.targets))]
    namespace={'re':re,'HTTPException':HTTPException,'base64':base64,'hashlib':hashlib,'secrets':secrets,'time':time,
        'hmac':__import__('hmac'),'resource':lambda:'https://api.ican.vip/expert-review/mcp','base':lambda:'https://api.ican.vip',
        'redirect_allowed':lambda u:u=='https://chatgpt.com/connector_platform_oauth_redirect',
        'client_metadata':AsyncMock(return_value={'redirect_uris':['https://chatgpt.com/connector_platform_oauth_redirect']})}
    exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),namespace)
    return namespace


def token_subject(scopes,*,kind='code',revoked=False,active=True,session_stamp='current'):
    """Run the real token/principal functions against a private grant store double."""
    api=subject();verifier='V'*64
    data={'actor':'synthetic-expert','client_id':'synthetic-cached-client','resource':api['resource'](),
        'scope':scopes,'session_stamp':'current','expires':time.time()+180,'used':False,
        'code_challenge':base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='),
        'redirect_uri':'https://chatgpt.com/connector_platform_oauth_redirect','family':'synthetic-family'}
    row=SimpleNamespace(document=data);created=[];db=SimpleNamespace(
        bind=SimpleNamespace(dialect=SimpleNamespace(name='postgresql')),commit=AsyncMock())
    @asynccontextmanager
    async def database():yield db
    async def lookup(database,record_kind,identifier,lock=False):
        if record_kind==kind:return row
        return SimpleNamespace(document={}) if record_kind=='revoked' and revoked else None
    def put(database,record_kind,identifier,document):created.append((record_kind,copy.deepcopy(document)))
    auths=types.ModuleType('open_webui.models.auths');users=types.ModuleType('open_webui.models.users')
    auths.Auths=SimpleNamespace(get_auth_by_id=AsyncMock(return_value=SimpleNamespace(active=active,session_stamp=session_stamp)))
    expert=SimpleNamespace(id='synthetic-expert',role='user')
    users.Users=SimpleNamespace(get_user_by_id=AsyncMock(return_value=expert))
    api.update(get_async_db=database,get=lookup,put=put,eligible_expert=AsyncMock(),
        sha=lambda value:hashlib.sha256(value.encode()).hexdigest())
    command={'grant_type':'refresh_token' if kind=='refresh' else 'authorization_code',
        'client_id':data['client_id'],'resource':data['resource'],'redirect_uri':data['redirect_uri'],
        'code':'synthetic-code','refresh_token':'synthetic-refresh','code_verifier':verifier}
    return SimpleNamespace(api=api,row=row,created=created,db=db,expert=expert,command=command,
        modules={'open_webui.models.auths':auths,'open_webui.models.users':users})


class ExpertScopeCompatTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api=subject();self.request={'client_id':'synthetic-cached-client','redirect_uri':'https://chatgpt.com/connector_platform_oauth_redirect',
            'response_type':'code','code_challenge_method':'S256','code_challenge':'A'*43,
            'resource':'https://api.ican.vip/expert-review/mcp','scope':'expert:read expert:write expert:confirm'}

    async def test_original_scope_request_and_current_request_both_validate(self):
        await self.api['validate_authorize'](None,self.request)
        await self.api['validate_authorize'](None,{**self.request,'scope':'expert:read expert:write expert:push offline_access'})

    async def test_compatibility_does_not_relax_scope_pkce_callback_or_audience(self):
        for changes in ({'scope':'expert:read expert:admin'},{'scope':'expert:confirm'},
            {'code_challenge_method':'plain'},{'redirect_uri':'https://other.example.invalid/callback'},
            {'resource':'https://care.ican.vip/expert-review/mcp'}):
            with self.assertRaises(HTTPException):await self.api['validate_authorize'](None,{**self.request,**changes})

    def test_alias_only_grants_original_explicit_push_capability(self):
        scopes=self.api['effective_scopes'](['expert:read','expert:confirm'])
        self.assertIn('expert:push',scopes)
        self.assertNotIn('expert:write',scopes)
        self.assertNotIn('expert:push',self.api['effective_scopes'](['expert:read','expert:write']))
        self.assertNotIn('expert:push',self.api['effective_scopes'](['confirm','expert:read']))

    def test_rotating_connection_contract_is_preserved_without_copying_old_grants(self):
        self.assertTrue(self.api['allows_refresh'](['expert:read','expert:confirm']))
        self.assertTrue(self.api['allows_refresh'](['expert:read','offline_access']))
        self.assertFalse(self.api['allows_refresh'](['expert:read','expert:write']))

    async def test_legacy_authorization_code_issues_new_rotating_tokens_and_keeps_wire_scope(self):
        scope='expert:read expert:write expert:confirm';context=token_subject(scope)
        with patch.dict(sys.modules,context.modules):result=await context.api['issue_token'](context.command)
        self.assertEqual(result['scope'],scope)
        self.assertTrue(result.get('refresh_token'))
        self.assertEqual([kind for kind,_ in context.created],['access','refresh'])
        self.assertTrue(context.row.document['used'])
        context.db.commit.assert_awaited_once()
        context.api['eligible_expert'].assert_awaited_once_with(context.expert)
        self.assertTrue(all(record['scope']==scope for _,record in context.created))

    async def test_refresh_is_not_accidentally_issued_to_ordinary_read_write_grant(self):
        context=token_subject('expert:read expert:write')
        with patch.dict(sys.modules,context.modules):result=await context.api['issue_token'](context.command)
        self.assertNotIn('refresh_token',result)
        self.assertEqual([kind for kind,_ in context.created],['access'])

    async def test_current_offline_scope_still_issues_refresh(self):
        context=token_subject('expert:read expert:write expert:push offline_access')
        with patch.dict(sys.modules,context.modules):result=await context.api['issue_token'](context.command)
        self.assertTrue(result.get('refresh_token'))
        self.assertEqual([kind for kind,_ in context.created],['access','refresh'])

    async def test_legacy_refresh_rotates_and_replay_is_rejected(self):
        context=token_subject('expert:read expert:write expert:confirm',kind='refresh')
        with patch.dict(sys.modules,context.modules):
            result=await context.api['issue_token'](context.command)
            with self.assertRaises(HTTPException) as failed:await context.api['issue_token'](context.command)
        self.assertEqual(failed.exception.status_code,400)
        self.assertTrue(result.get('refresh_token'))
        self.assertEqual(len(context.created),2)
        self.assertTrue(all(record['family']=='synthetic-family' for _,record in context.created))

    async def test_principal_uses_legacy_push_alias_but_still_checks_expert_identity(self):
        context=token_subject('expert:read expert:confirm',kind='access')
        with patch.dict(sys.modules,context.modules):
            expert=await context.api['principal']('Bearer synthetic-access',['expert:read','expert:push'])
            with self.assertRaises(HTTPException) as failed:
                await context.api['principal']('Bearer synthetic-access',['expert:read','expert:write'])
        self.assertIs(expert,context.expert)
        self.assertEqual(failed.exception.status_code,403)
        context.api['eligible_expert'].assert_awaited_once_with(context.expert)

    async def test_principal_does_not_upgrade_read_write_or_skip_revoked_disabled_identity(self):
        for scope,options,status in [
            ('expert:read expert:write',{},403),('expert:confirm',{},403),
            ('expert:read expert:confirm',{'revoked':True},401),
            ('expert:read expert:confirm',{'active':False},401),
            ('expert:read expert:confirm',{'session_stamp':'obsolete'},401)]:
            context=token_subject(scope,kind='access',**options)
            with patch.dict(sys.modules,context.modules),self.assertRaises(HTTPException) as failed:
                await context.api['principal']('Bearer synthetic-access',['expert:read','expert:push'])
            self.assertEqual(failed.exception.status_code,status)
            context.api['eligible_expert'].assert_not_awaited()


if __name__=='__main__':unittest.main()
