import importlib.util
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

backup_spec = importlib.util.spec_from_file_location('care_backup_mod', ROOT / 'deploy/backup_care.py')
backup_mod = importlib.util.module_from_spec(backup_spec)
backup_spec.loader.exec_module(backup_mod)

offsite_spec = importlib.util.spec_from_file_location('care_offsite_mod', ROOT / 'deploy/export_encrypted_backup.py')
offsite_mod = importlib.util.module_from_spec(offsite_spec)
offsite_spec.loader.exec_module(offsite_mod)


class EncryptedOffsiteBackupTest(unittest.TestCase):
    def _seed_root_with_daily_backup(self, root: Path, stamp: str = '20261217T060000Z') -> None:
        data = root / 'data'
        (data / 'care_usage').mkdir(parents=True)
        (data / 'uploads').mkdir(parents=True)
        (data / 'retained_history').mkdir(parents=True)
        (data / 'uploads/tongue.jpg').write_bytes(b'synthetic-image-payload')
        (data / 'retained_history/knowledge.sqlite').write_bytes(b'static-knowledge-fixture')
        for db_path in (data / 'webui.db', data / 'care_usage/usage.sqlite'):
            with closing(sqlite3.connect(db_path)) as db:
                db.execute('CREATE TABLE clinical_proof(note TEXT)')
                db.execute("INSERT INTO clinical_proof VALUES('synthetic-preserved-row')")
                db.commit()
        (root / 'env').write_text('DASHSCOPE_API_KEY=do-not-export-by-default\n', encoding='utf-8')
        (root / 'release.json').write_text('{"version":"2026.12.17.2"}\n', encoding='utf-8')
        with patch.object(backup_mod.time, 'strftime', return_value=stamp):
            backup_mod.backup(root, dump_vector=False)

    def test_clinical_export_excludes_secrets_and_verifies_roundtrip_decryption(self):
        with tempfile.TemporaryDirectory(prefix='care-offsite-test-') as tmp:
            base = Path(tmp)
            root = base / 'preview'
            out_dir = base / 'offsite'
            key_file = base / 'backup.key'
            key_file.write_text('synthetic-offsite-passphrase-20261217-strong!\n', encoding='utf-8')
            key_file.chmod(0o600)

            self._seed_root_with_daily_backup(root, '20261217T060000Z')
            manifest = offsite_mod.export_bundle(root, out_dir, key_file, scope='clinical')
            self.assertEqual(manifest['snapshot_utc'], '20261217T060000Z')
            self.assertEqual(manifest['scope'], 'clinical')
            self.assertFalse(manifest['includes_env_secrets'])
            self.assertNotIn('env', manifest['included_entries'])
            self.assertNotIn('retained_history', manifest['included_entries'])
            self.assertIn('webui.db', manifest['included_entries'])
            self.assertIn('uploads', manifest['included_entries'])

            manifest_path = out_dir / 'care-backup-20261217T060000Z-clinical.manifest.json'
            enc_path = out_dir / manifest['encrypted_filename']
            self.assertTrue(manifest_path.is_file())
            self.assertTrue(enc_path.is_file())
            self.assertNotIn(b'synthetic-preserved-row', enc_path.read_bytes())

            verified = offsite_mod.verify_bundle(manifest_path, key_file)
            self.assertTrue(verified['verified'])
            self.assertEqual(verified['sqlite_quick_check'], 'ok')

            # Wrong passphrase must fail verification
            wrong_key = base / 'wrong.key'
            wrong_key.write_text('wrong-offsite-passphrase-20261217-value!!\n', encoding='utf-8')
            wrong_key.chmod(0o600)
            with self.assertRaisesRegex(ValueError, 'Decryption failed'):
                offsite_mod.verify_bundle(manifest_path, wrong_key)

            # Group/world readable passphrase file must be rejected
            insecure_key = base / 'insecure.key'
            insecure_key.write_text('synthetic-offsite-passphrase-20261217-strong!\n', encoding='utf-8')
            insecure_key.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'owner-only'):
                offsite_mod.verify_bundle(manifest_path, insecure_key)

    def test_retention_prunes_older_bundles_of_same_scope_and_detects_corruption(self):
        with tempfile.TemporaryDirectory(prefix='care-offsite-retention-') as tmp:
            base = Path(tmp)
            root = base / 'preview'
            out_dir = base / 'offsite'
            key_file = base / 'backup.key'
            key_file.write_text('synthetic-offsite-passphrase-20261217-strong!\n', encoding='utf-8')
            key_file.chmod(0o600)

            self._seed_root_with_daily_backup(root, '20261216T060000Z')
            with patch.object(backup_mod.time, 'strftime', return_value='20261217T060000Z'):
                backup_mod.backup(root, dump_vector=False)

            offsite_mod.export_bundle(root, out_dir, key_file, snapshot='20261216T060000Z', scope='clinical', retention=1)
            latest = offsite_mod.export_bundle(root, out_dir, key_file, snapshot='20261217T060000Z', scope='clinical', retention=1)
            self.assertFalse((out_dir / 'care-backup-20261216T060000Z-clinical.manifest.json').exists())
            self.assertFalse((out_dir / 'care-backup-20261216T060000Z-clinical.tar.gz.enc').exists())

            latest_manifest = out_dir / 'care-backup-20261217T060000Z-clinical.manifest.json'
            latest_enc = out_dir / latest['encrypted_filename']
            raw = bytearray(latest_enc.read_bytes())
            raw[-1] ^= 0xFF
            latest_enc.write_bytes(bytes(raw))
            with self.assertRaisesRegex(ValueError, 'SHA-256 checksum mismatch'):
                offsite_mod.verify_bundle(latest_manifest, key_file)


if __name__ == '__main__':
    unittest.main()
