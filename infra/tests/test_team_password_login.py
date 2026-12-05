"""팀 도메인은 기존 Google DB·계정을 쓰지 않고 새 로컬 관리자 DB를 사용한다."""
import json
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class PasswordLogin(unittest.TestCase):
    def test_no_google_or_existing_sessions(self):
        cfg = json.loads(subprocess.check_output([
            'docker','compose','-f',str(ROOT/'compose/team-grafana.yaml'),'config','--format','json'],
            env={**os.environ,'TEAM_ADMIN_VOLUME':'empty-admin-fixture','TEAM_BE_READ_PASSWORD':'fixture-only'}))
        service = cfg['services']['team-grafana']
        env = service['environment']
        self.assertEqual(env['GF_SECURITY_ADMIN_USER'], 'admin')
        self.assertNotIn('GF_SECURITY_ADMIN_PASSWORD', env)
        self.assertNotIn('env_file', service)
        for setting in ('GF_AUTH_GOOGLE_ENABLED','GF_AUTH_ANONYMOUS_ENABLED','GF_AUTH_BASIC_ENABLED',
                        'GF_AUTH_PROXY_ENABLED','GF_USERS_ALLOW_SIGN_UP','GF_AUTH_DISABLE_LOGIN_FORM','GF_AUTH_DISABLE_LOGIN'):
            self.assertEqual(env[setting], 'false')
        self.assertEqual(cfg['volumes']['team-data']['name'], 'empty-admin-fixture')
        self.assertEqual(env['GF_SECURITY_ADMIN_PASSWORD__FILE'], '/run/secrets/admin-password')
        self.assertNotIn('ports', service)
        root = ROOT/'observability/team-grafana/admin-provisioning'
        ds = json.loads((root/'datasources/admin.yaml').read_text())['datasources']
        self.assertEqual({(i['orgId'], i['uid']) for i in ds}, {(1,'be-prom'),(1,'be-loki')})
        providers = json.loads((root/'dashboards/admin.yaml').read_text())['providers']
        self.assertEqual([(i['orgId'],i['options']['path'].split('/')[-1]) for i in providers],[(1,'be')])
