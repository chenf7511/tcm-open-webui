"""Export the existing first-stage field catalogue without changing the source repository."""

import argparse
import json
import subprocess
from pathlib import Path


def export(source, revision='HEAD', node='node'):
    script = Path(__file__).with_suffix('.mjs')
    return json.loads(subprocess.check_output([node, str(script), str(source), revision], encoding='utf-8'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--node', default='node')
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / 'backend/open_webui/utils/customer_care_intake.json'
    result = export(args.source, args.revision, args.node)
    if args.check:
        assert json.loads(target.read_text(encoding='utf-8')) == result, 'First-stage source export differs'
    else:
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('First-stage catalogue: ' + str(sum(len(group['fields']) for group in result['catalogue']['groups'])) + ' original fields')
