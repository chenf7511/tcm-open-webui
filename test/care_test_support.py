"""Recycle only the synthetic records created by this test invocation."""

import sys
from contextlib import contextmanager

import httpx


class SyntheticClient(httpx.Client):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.created_cases = {}

    def request(self, method, url, **kwargs):
        response = super().request(method, url, **kwargs)
        if response.request.method == 'POST' and response.request.url.path == '/api/v1/hospital/residents' and response.is_success:
            result = response.json()
            if result.get('created') and result.get('resident'):
                row = result['resident']
                self.created_cases[row['id']] = (row['number'], response.request.headers.get('Authorization'))
        return response

    def recycle_created(self):
        failures = []
        for resident_id, (number, authorization) in self.created_cases.items():
            path = '/api/v1/hospital/residents/' + resident_id
            headers = {'Authorization': authorization}
            try:
                current = super().request('GET', path, headers=headers)
                if current.status_code in (404, 410):
                    continue
                row = current.raise_for_status().json()
                assert row['number'] == number, 'Synthetic record identity changed'
                super().request('DELETE', path, headers=headers, json={
                    'revision': row['revision'], 'number': number, 'reason': '自动回收本次验证创建的合成档案',
                }).raise_for_status()
            except Exception as error:
                failures.append(resident_id + ':' + type(error).__name__)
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
