"""Export the existing first-stage field catalogue without changing the source repository."""

import argparse
import hashlib
import json
import runpy
import subprocess
from pathlib import Path


def export(source):
    module = runpy.run_path(str(source / 'app/consultation/intake_fields.py'))
    catalogue = module['catalogue']()
    files = ('app/consultation/intake_fields.py', 'app/consultation/schemas.py', 'app/schemas.py')
    return {
        'source_repository': 'chenf7511/tcm-agent',
        'source_commit': subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip(),
        'source_files': {name: hashlib.sha256((source / name).read_bytes()).hexdigest() for name in files},
        'catalogue': catalogue,
        'profile_source': 'app/schemas.py:ConsultationProfileInput',
        'chief_complaint_source': 'app/consultation/schemas.py:StructuredChiefComplaintInput.symptom',
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / 'backend/open_webui/utils/customer_care_intake.json'
    result = export(args.source)
    if args.check:
        assert json.loads(target.read_text(encoding='utf-8')) == result, 'First-stage source export differs'
    else:
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('First-stage catalogue: ' + str(sum(len(group['fields']) for group in result['catalogue']['groups'])) + ' original fields')
