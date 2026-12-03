"""Remove only the synthetic records created by this test invocation."""

import sys
from contextlib import contextmanager
from uuid import uuid4

import httpx


class SyntheticClient(httpx.Client):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.created_cases = {}
        self.created_files = {}

    def request(self, method, url, **kwargs):
        response = super().request(method, url, **kwargs)
        if response.request.method == 'POST' and response.request.url.path == '/api/v1/hospital/residents' and response.is_success:
            result = response.json()
            if result.get('created') and result.get('resident'):
                row = result['resident']
                self.created_cases[row['id']] = (row['number'], response.request.headers.get('Authorization'))
        if response.request.method == 'POST' and response.request.url.path == '/api/v1/files/' and response.is_success:
            result = response.json()
            if result.get('id'):
                self.created_files[result['id']] = response.request.headers.get('Authorization')
        return response

    def recycle_created(self):
        failures = []
        for resident_id, (number, authorization) in self.created_cases.items():
            path = '/api/v1/hospital/residents/' + resident_id
            headers = {'Authorization': authorization}
            try:
                current = super().request('GET', path, headers=headers)
                if current.status_code == 404:
                    continue
                if current.status_code == 410:
                    records = super().request('GET', '/api/v1/hospital/recycle-bin', headers=headers).raise_for_status().json()['records']
                    row = next(record for record in records if record['id'] == resident_id)
                else:
                    row = current.raise_for_status().json()
                assert row['number'] == number, 'Synthetic record identity changed'
                if row.get('deleted_at') is None:
                    row = super().request('DELETE', path, headers=headers, json={
                        'revision': row['revision'], 'number': number, 'reason': '自动回收本次验证创建的合成档案',
                    }).raise_for_status().json()['resident']
                super().request('DELETE', path + '/purge', headers=headers, json={
                    'revision': row['revision'], 'number': number, 'confirmed': True, 'request_id': str(uuid4()),
                }).raise_for_status()
            except Exception as error:
                failures.append(resident_id + ':' + type(error).__name__)
        for file_id, authorization in self.created_files.items():
            try:
                path = '/api/v1/files/' + file_id
                response = super().request('GET', path, headers={'Authorization': authorization})
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                super().request('DELETE', path, headers={'Authorization': authorization}).raise_for_status()
            except Exception as error:
                failures.append(file_id + ':' + type(error).__name__)
        return failures


@contextmanager
def synthetic_client(base_url, timeout):
    with SyntheticClient(base_url=base_url, timeout=timeout) as client:
        try:
            yield client
        finally:
            original_failure = sys.exc_info()[0] is not None
            failures = client.recycle_created()
            if failures:
                message = 'Synthetic cleanup failed: ' + ', '.join(failures)
                if original_failure:
                    print(message, file=sys.stderr)
                else:
                    raise AssertionError(message)
