import importlib.util,json,tempfile,unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('source_archive',Path(__file__).resolve().parents[1]/'deploy/archive_legacy_sources.py')
archive=importlib.util.module_from_spec(spec);spec.loader.exec_module(archive)


class SourcePreservationTest(unittest.TestCase):
    def test_exact_originals_deduplicate_and_survive_old_directory_removal(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir();(source/'a.json').write_bytes(b'exact original');(source/'b.json').write_bytes(b'exact original')
            target=root/'archive';result=archive.preserve({'synthetic':source},target)
            self.assertEqual(result['files'],2);self.assertEqual(result['unique_blobs'],1)
            (source/'a.json').unlink();(source/'b.json').unlink()
            self.assertEqual(next((target/'blobs').iterdir()).read_bytes(),b'exact original')
    def test_login_state_and_keys_are_not_copied_into_data_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir()
            (source/'source-login.json').write_text('DO_NOT_COPY');(source/'secret.key').write_text('DO_NOT_COPY')
            (source/'cloud-profile').mkdir();(source/'cloud-profile/Cookies').write_text('DO_NOT_COPY')
            (source/'raw.json.enc').write_bytes(b'ciphertext')
            result=archive.preserve({'synthetic':source},root/'archive')
            self.assertEqual(result['files'],1);self.assertEqual(sum(result['excluded'].values()),3)
            self.assertEqual(next((root/'archive/blobs').iterdir()).read_bytes(),b'ciphertext')


if __name__=='__main__':unittest.main()
