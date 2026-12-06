import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('care_context_pilot', Path(__file__).resolve().parents[1] / 'deploy/care_context_pilot.py')
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)


class PilotConfigurationTest(unittest.TestCase):
    def test_only_reviewed_single_test_institution_is_accepted(self):
        hospital = '917e1923-0384-47d1-a1a1-d782920fe193'
        value = {**dict.fromkeys(pilot.POLICIES, 'v1'),
                 **{key: bounds[0] for key,bounds in pilot.LIMITS.items()},
                 'CARE_CONTEXT_HOSPITAL_IDS': hospital, 'CARE_CONTEXT_MODEL_ID': 'deepseek-v4.1-flash-1017'}
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE care_hospital_workspace(id TEXT,name TEXT,active INTEGER)')
            db.execute('INSERT INTO care_hospital_workspace VALUES(?,?,1)', (hospital,'岐元测试机构'))
            path = Path(folder) / 'pilot.json'
            path.write_text(json.dumps(value),encoding='utf-8')
            self.assertEqual(pilot.load_pilot(path,db)['CARE_CONTEXT_HOSPITAL_IDS'],hospital)
            for patch in ({'CARE_CONTEXT_HOSPITAL_IDS':''}, {'CARE_CONTEXT_HOSPITAL_IDS':hospital+',other'},
                          {'CARE_CONTEXT_SOFT_INPUT_TOKENS':True}, {'CARE_CONTEXT_SOURCE_MAX_CALLS':25},
                          {'CARE_CONTEXT_MODEL_ID':'other'}, {'UNREVIEWED':'value'}):
                path.write_text(json.dumps({**value,**patch}),encoding='utf-8')
                with self.assertRaises((ValueError,TypeError)):
                    pilot.load_pilot(path,db)
            path.write_text(json.dumps(value),encoding='utf-8')
            db.execute('UPDATE care_hospital_workspace SET name=?', ('合作机构',))
            with self.assertRaises(ValueError):pilot.load_pilot(path,db)

    def test_all_active_is_an_explicit_platform_rollout(self):
        value={**dict.fromkeys(pilot.POLICIES,'v1'),**{key:bounds[0] for key,bounds in pilot.LIMITS.items()},
            'CARE_CONTEXT_HOSPITAL_IDS':'all_active','CARE_CONTEXT_MODEL_ID':'deepseek-v4.1-flash-1017'}
        with tempfile.TemporaryDirectory() as folder,sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE care_hospital_workspace(id TEXT,name TEXT,active INTEGER)')
            path=Path(folder)/'rollout.json';path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):pilot.load_pilot(path,db)
            db.execute("INSERT INTO care_hospital_workspace VALUES('formal','正式合作机构',1)")
            self.assertEqual(pilot.load_pilot(path,db)['CARE_CONTEXT_HOSPITAL_IDS'],'')
