import importlib.util,json,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import closing

def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).resolve().parents[1]/'deploy'/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class LegacyAliasTest(unittest.TestCase):
    def test_exact_public_clients_are_idempotent_and_no_secrets_or_callback_expansion(self):
        subject=load('import_expert_public_clients')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);database=root/'own.sqlite';source=root/'public.json'
            with closing(sqlite3.connect(database)) as db:db.execute('CREATE TABLE care_expert_oauth(id PRIMARY KEY,kind,document)');db.commit()
            record={'client_id':'public-test-id','client_name':'same connection','redirect_uris':list(subject.ALLOWED),'token_endpoint_auth_method':'none'}
            source.write_text(json.dumps([record]));self.assertEqual(subject.transfer(database,source)['public_clients_imported'],1)
            self.assertEqual(subject.transfer(database,source)['identical_existing_clients'],1)
            for bad in ({**record,'client_secret':'never copy'},{**record,'redirect_uris':['https://untrusted.invalid']}):
                source.write_text(json.dumps([bad]))
                with self.assertRaises(AssertionError):subject.transfer(database,source)
            source.write_text(json.dumps([{**record,'client_name':'changed'}]))
            with self.assertRaisesRegex(AssertionError,'differs'):subject.transfer(database,source)

    def test_proxy_changes_only_original_expert_paths_and_keeps_other_hosts(self):
        subject=load('route_legacy_expert')
        old='api.ican.vip {\n        handle {\n                reverse_proxy 127.0.0.1:8000\n        }\n}\nother.example {\n reverse_proxy 127.0.0.1:9000\n}\n'
        new=subject.candidate(old)
        self.assertEqual(new.replace(subject.BLOCK,''),old)
        self.assertIn('reverse_proxy 127.0.0.1:8000',new)
        self.assertEqual(subject.candidate(new),new)
        with self.assertRaises(AssertionError):subject.candidate(old.replace('        handle {','        route {'))

    def test_formatted_tabs_keep_wechat_and_catchall_and_repeat_safely(self):
        subject=load('route_legacy_expert')
        before='api.ican.vip {\n\t@wechat path /verification.txt\n\thandle @wechat {\n\t\tfile_server\n\t}\n\thandle {\n\t\treverse_proxy 127.0.0.1:8000\n\t}\n\tencode gzip\n}\ncare.ican.vip {\n\treverse_proxy 127.0.0.1:28184\n}\n'
        after=subject.candidate(before)
        start=after.index('\t# Stable expert connection;')
        end=after.index('\thandle {',start)
        self.assertEqual(after[:start]+after[end:],before)
        self.assertEqual(subject.candidate(after),after)
        with self.assertRaises(AssertionError):subject.candidate(after.replace('reverse_proxy 127.0.0.1:28184','reverse_proxy 127.0.0.1:8888',1))


if __name__=='__main__':unittest.main()
