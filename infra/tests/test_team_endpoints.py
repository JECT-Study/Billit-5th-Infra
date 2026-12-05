from pathlib import Path
from runpy import run_path
import unittest

check = run_path(str(Path(__file__).resolve().parents[1]/'scripts/check-team-endpoints.py'))['check']


class TeamEndpoints(unittest.TestCase):
    @staticmethod
    def healthy(url):
        if url.endswith('/login/google') or url.endswith('/api/health'): return 404, b''
        if url.endswith('/api/user'): return 401, b''
        if url.endswith('/healthz'): return 200, b'ok\n'
        if url.startswith('https://dev.') and url.endswith('/readyz'): return 200, b'{"status":"UP"}'
        if url.endswith('/readyz'): return 200, b'ready\n'
        return 200, b''

    def test_success(self):
        self.assertEqual(check(self.healthy), [])

    def test_distinguishes_denial_redirect_outage_and_wrong_body(self):
        def broken(url):
            if url.endswith('/login/google'): return 302, b''
            if url.endswith('/api/user'): return 200, b''
            if url.endswith('/readyz'): return 200, b'<html/>'
            if url.endswith('/healthz'): raise TimeoutError()
            return self.healthy(url)
        self.assertEqual(len(check(broken)), 5)
