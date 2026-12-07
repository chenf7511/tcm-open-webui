import importlib.util
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('unpack', Path(__file__).resolve().parents[1] / 'deploy/care_frontend_unpack.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class FrontendUnpackTests(unittest.TestCase):
    def archive(self, path, rows):
        with tarfile.open(path, 'w:gz') as tar:
            for name, body, kind in rows:
                info = tarfile.TarInfo(name)
                if kind == 'link':
                    info.type = tarfile.SYMTYPE
                    info.linkname = '/outside'
                    tar.addfile(info)
                else:
                    info.size = len(body)
                    tar.addfile(info, io.BytesIO(body))

    def test_identical_shared_changed_file_never_overwrites_old_inode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); old = root / 'old'; old.mkdir()
            (old / 'same.js').write_bytes(b'unchanged')
            prefix = b'x' * (1024 * 1024 + 7)
            (old / 'changed.js').write_bytes(prefix + b'old')
            archive = root / 'build.tar.gz'
            self.archive(archive, [('same.js', b'unchanged', ''), ('changed.js', prefix + b'new', ''), ('nested/new.js', b'added', '')])
            new = root / 'new'
            real_open = Path.open
            def no_duplicate_copy(path, *args, **kwargs):
                self.assertFalse(path.name.startswith('same.js.unpack-'), 'Identical file must never get a duplicate temporary copy')
                return real_open(path, *args, **kwargs)
            with patch.object(Path, 'open', no_duplicate_copy):
                self.assertEqual(tool.extract_frontend(archive, new, old), 1)
            self.assertTrue(os.path.samefile(old / 'same.js', new / 'same.js'))
            self.assertFalse(os.path.samefile(old / 'changed.js', new / 'changed.js'))
            self.assertEqual((old / 'changed.js').read_bytes(), prefix + b'old')
            self.assertEqual((new / 'changed.js').read_bytes(), prefix + b'new')
            self.assertEqual((new / 'nested/new.js').read_bytes(), b'added')
            self.assertFalse(list(new.rglob('*.unpack-*')))

    def test_unsafe_paths_links_and_duplicates_are_rejected(self):
        for rows in [[('../escape', b'x', '')], [('/absolute', b'x', '')], [('link', b'', 'link')], [('same', b'a', ''), ('same', b'b', '')]]:
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as temp:
                root = Path(temp); old = root / 'old'; old.mkdir()
                archive = root / 'build.tar.gz'; self.archive(archive, rows)
                with self.assertRaises(ValueError):
                    tool.extract_frontend(archive, root / 'new', old)
                self.assertFalse((root / 'escape').exists())

    def test_compatibility_keeps_one_original_generation_not_inherited_history(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);previous=root/'empty';previous.mkdir()
            for i in range(4):
                archive=root/(str(i)+'.tar.gz')
                self.archive(archive,[(f'_app/immutable/version-{i}.js',str(i).encode(),'')])
                current=root/str(i)/'frontend'
                tool.extract_frontend(archive,current,previous)
                if i:tool.carry_previous_assets(previous,current)
                names={p.name for p in (current/'_app/immutable').iterdir()}
                self.assertEqual(names,{f'version-{i}.js'} | ({f'version-{i-1}.js'} if i else set()))
                self.assertEqual(set(tool.verified_inventory(current)),{f'_app/immutable/version-{i}.js'})
                previous=current

    def test_missing_or_tampered_original_inventory_blocks_carry(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);previous=root/'old';previous.mkdir()
            with self.assertRaisesRegex(ValueError,'Bootstrap'):tool.verified_inventory(previous)
            archive=root/'build.tar.gz';self.archive(archive,[('_app/immutable/a.js',b'original','')])
            current=root/'new'/'frontend';tool.extract_frontend(archive,current,previous)
            (current/'_app/immutable/a.js').write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError,'differs'):tool.verified_inventory(current)


if __name__ == '__main__':
    unittest.main()
