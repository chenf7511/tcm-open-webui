"""Reproduce original ChatGPT scope requests without importing an application DB."""
import ast,unittest,re
from pathlib import Path
from unittest.mock import AsyncMock
from fastapi import HTTPException


def subject():
    path=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_expert_oauth.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    names={'effective_scopes','allows_refresh','validate_authorize'}
    nodes=[n for n in tree.body if (isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in names)
        or (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SCOPES' for t in n.targets))]
    namespace={'re':re,'HTTPException':HTTPException,'resource':lambda:'https://api.ican.vip/expert-review/mcp',
        'redirect_allowed':lambda u:u=='https://chatgpt.com/connector_platform_oauth_redirect',
        'client_metadata':AsyncMock(return_value={'redirect_uris':['https://chatgpt.com/connector_platform_oauth_redirect']})}
    exec(compile(ast.Module(nodes,type_ignores=[]),str(path),'exec'),namespace)
    return namespace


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


if __name__=='__main__':unittest.main()
