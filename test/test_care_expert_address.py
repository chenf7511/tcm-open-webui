"""Stable MCP audience and independent web origin are separate contracts."""
import ast
import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch
from fastapi import HTTPException


def subject():
    path=Path(__file__).resolve().parents[1]/'backend/open_webui/utils/care_expert_oauth.py'
    tree=ast.parse(path.read_text(encoding='utf-8'))
    names={'public_base','base','web_base','resource'}
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    namespace={'os':os,'urlsplit':urlsplit,'HTTPException':HTTPException}
    exec(compile(ast.Module(functions,type_ignores=[]),str(path),'exec'),namespace)
    return namespace


class ExpertAddressTest(unittest.TestCase):
    def test_separate_issuer_retains_original_resource_and_new_web_login(self):
        api=subject()
        with patch.dict(os.environ,{'CARE_PUBLIC_URL':'https://care.ican.vip','CARE_EXPERT_PUBLIC_URL':'https://api.ican.vip'}):
            self.assertEqual(api['resource'](),'https://api.ican.vip/expert-review/mcp')
            self.assertEqual(api['base'](),'https://api.ican.vip')
            self.assertEqual(api['web_base'](),'https://care.ican.vip')

    def test_default_and_local_qa_are_backward_compatible(self):
        api=subject()
        with patch.dict(os.environ,{'CARE_PUBLIC_URL':'http://127.0.0.1:28190','CARE_EXPERT_PUBLIC_URL':''}):
            self.assertEqual(api['base'](),'http://127.0.0.1:28190')

    def test_unsafe_public_bases_are_not_accepted(self):
        api=subject()
        for url in ('https://','http://example.com','https://example.com/path','https://user@example.com','https://example.com?query=1','https://example.com#fragment'):
            with self.assertRaises(HTTPException):api['public_base'](url)


if __name__=='__main__':unittest.main()
