"""Real PDF/Tika/ACL evidence in isolated synthetic QA; no real model calls."""
import hashlib
import io
import json
import os
import time
from pathlib import Path
from uuid import uuid4
import httpx


def pdf_fixture():
    pages = [
        ['SYNTHETIC REPORT - NOT A REAL PATIENT', 'Report date: 2026-11-16',
         'Test                 Result        Unit', 'Potassium            5.5           mmol/L',
         'Sodium               134           mmol/L', 'Sampling: before/after dialysis UNKNOWN'],
        ['SYNTHETIC CORRECTION - NOT A REAL PATIENT', 'Report date: 2026-12-05',
         'Potassium            6.1           mmol/L', 'Allergy: UNKNOWN',
         'Status: DRAFT - NOT CONFIRMED', 'Prior plan: WITHDRAWN - NOT ADOPTED']]
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'', b'<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>']
    refs = []
    for lines in pages:
        page_id, stream_id = len(objects) + 1, len(objects) + 2
        refs.append(str(page_id) + ' 0 R')
        stream = ('BT /F1 12 Tf 45 760 Td 18 TL ' + '\n'.join(
            '(' + line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') + ') Tj T*' for line in lines) + ' ET').encode()
        objects.extend([f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {stream_id} 0 R >>'.encode(),
                        b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream'])
    objects[1] = ('<< /Type /Pages /Kids [' + ' '.join(refs) + '] /Count ' + str(len(pages)) + ' >>').encode()
    raw, offsets = bytearray(b'%PDF-1.4\n'), [0]
    for i, body in enumerate(objects, 1):
        offsets.append(len(raw)); raw.extend(f'{i} 0 obj\n'.encode() + body + b'\nendobj\n')
    xref = len(raw)
    raw.extend(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        raw.extend(f'{offset:010d} 00000 n \n'.encode())
    raw.extend(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(raw)


def main():
    assert os.getenv('APP_BUILD_HASH') == 'care-context-qa-20261205'
    accounts = json.loads(Path('/tmp/care-context-qa-accounts.json').read_text())
    report = {'synthetic_only': True, 'real_file_bytes': True, 'real_model_calls': 0, 'checks': {}}
    with httpx.Client(base_url='http://127.0.0.1:8080', timeout=90) as client:
        headers = {}
        for role in ('admin', 'doctor', 'outsider'):
            auth = client.post('/api/v1/auths/signin', json={'email': role + '@workspace-qa.example.invalid',
                'password': accounts[role]}).raise_for_status().json()
            headers[role] = {'Authorization': 'Bearer ' + auth['token']}
        config = client.get('/api/v1/retrieval/config', headers=headers['admin']).raise_for_status().json()
        report['original_engine'] = config.get('CONTENT_EXTRACTION_ENGINE')
        client.post('/api/v1/retrieval/config/update', headers=headers['admin'], json={
            'CONTENT_EXTRACTION_ENGINE': ''}).raise_for_status()
        def processing(identifier):
            for _ in range(60):
                state = client.get('/api/v1/files/' + identifier + '/process/status', headers=headers['doctor']).raise_for_status().json()
                if state.get('status') in ('failed', 'completed'):
                    return state
                time.sleep(0.5)
            raise TimeoutError('File processing did not finish')
        raw = pdf_fixture()
        baseline = client.post('/api/v1/files/?process=true&process_in_background=false', headers=headers['doctor'],
            files={'file': ('synthetic-baseline.pdf', raw, 'application/pdf')})
        report['baseline_http_status'] = baseline.status_code
        if baseline.is_success:
            item = baseline.json()
            state = processing(item['id'])
            report['baseline_processing_status'] = state.get('status')
            report['baseline_error'] = state.get('error')
            assert state['status'] == 'failed', 'Recheck the slim parser capability before claiming a gap'
        # Existing shared Tika, QA config only. Never modifies production config.
        client.post('/api/v1/retrieval/config/update', headers=headers['admin'], json={
            'CONTENT_EXTRACTION_ENGINE': 'tika', 'TIKA_SERVER_URL': 'http://tika:9998'}).raise_for_status()
        uploaded = client.post('/api/v1/files/?process=true&process_in_background=false', headers=headers['doctor'],
            files={'file': ('synthetic-two-page.pdf', raw, 'application/pdf')}).raise_for_status().json()
        identifier = uploaded['id']
        assert processing(identifier)['status'] == 'completed'
        parsed = client.get('/api/v1/files/' + identifier + '/data/content', headers=headers['doctor']).raise_for_status().json()['content']
        expected = ['2026-11-16', '2026-12-05', '5.5', '6.1', '134', 'mmol/L', 'UNKNOWN', 'DRAFT', 'WITHDRAWN']
        report['extracted_markers'] = {word: word in parsed for word in expected}
        assert all(report['extracted_markers'].values()), parsed
        report['checks']['two_page_dates_table_values_units_and_unknown_withdrawal'] = 'passed'
        fetched = client.get('/api/v1/files/' + identifier + '/content', headers=headers['doctor']).raise_for_status().content
        assert hashlib.sha256(fetched).digest() == hashlib.sha256(raw).digest()
        report['checks']['original_bytes_roundtrip_sha256'] = 'passed'
        assert client.get('/api/v1/files/' + identifier + '/content', headers=headers['outsider']).status_code in (401, 403, 404)
        assert client.get('/api/v1/files/' + identifier + '/data/content', headers=headers['outsider']).status_code in (401, 403, 404)
        report['checks']['unrelated_user_original_and_extraction_denied'] = 'passed'
        # Image upload is an original, not a confirmed structured clinical observation.
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (1000, 440), 'white')
        draw = ImageDraw.Draw(image)
        for i, line in enumerate(['SYNTHETIC IMAGE - NOT A REAL PATIENT', 'REPORT DATE 2026-12-05',
                                  'POTASSIUM 6.1 mmol/L', 'ALLERGY UNKNOWN', 'DRAFT / NOT CONFIRMED']):
            draw.text((30, 25 + i * 75), line, fill='black', font_size=30)
        buffer = io.BytesIO(); image.save(buffer, format='PNG'); image_raw = buffer.getvalue()
        picture = client.post('/api/v1/files/?process=false', headers=headers['doctor'],
            files={'file': ('synthetic-report.png', image_raw, 'image/png')}).raise_for_status().json()
        image_id = picture['id']
        original = client.get('/api/v1/files/' + image_id + '/content', headers=headers['doctor']).raise_for_status().content
        assert original == image_raw
        report['checks']['image_original_bytes_preserved_not_ocr_confirmed_fact'] = 'passed'
        private = Path('/app/backend/data/context-acceptance')
        private.mkdir(mode=0o700, exist_ok=True)
        (private / 'synthetic-report.png').write_bytes(image_raw)
        (private / 'synthetic-two-page.pdf').write_bytes(raw)
        (private / 'file-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
        (private / 'file-fixture.json').write_text(json.dumps({'pdf_id': identifier, 'image_id': image_id}))
        print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
