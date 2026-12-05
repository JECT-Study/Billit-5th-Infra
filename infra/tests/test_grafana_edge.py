"""격리된 팀 Grafana 라우팅과 인증서 발급 명령의 회귀 검사."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RENDER = (ROOT / 'scripts/render-nginx.sh').read_text()
FUNCTIONS = RENDER[RENDER.index('grafana_locations()'):RENDER.index('common_headers=')]
CERT = (ROOT / 'scripts/ject-cert').read_text()


def shell(script, **env):
    return subprocess.run(['bash', '-c', 'set -eu\n' + script],
                          env={**os.environ, **env}, text=True, capture_output=True, timeout=10)


class TeamGrafanaEdge(unittest.TestCase):
    def test_upstream_must_be_configured_private_dev_gateway(self):
        for domain, candidate, dev, ok in [
            ('', '', '', True),
            ('grafana.billit.kr', '', '', True),
            ('grafana.billit.kr', '10.1.0.18:8080', '10.1.0.18:8080', True),
            ('grafana.billit.kr', '172.31.5.1:8080', '172.31.5.1:8080', True),
            ('grafana.billit.kr', '192.168.4.2:8080', '192.168.4.2:8080', True),
            ('grafana.billit.kr', '10.1.0.18:8080', '10.1.0.19:8080', False),
            ('grafana.billit.kr', '10.1.0.18:3000', '10.1.0.18:3000', False),
            ('grafana.billit.kr', '172.32.0.1:8080', '172.32.0.1:8080', False),
            ('grafana.billit.kr', '10.1.400.2:8080', '10.1.400.2:8080', False),
            ('billit.kr', '', '', False),
        ]:
            with self.subTest(domain=domain, candidate=candidate, dev=dev):
                r = shell(FUNCTIONS + '\nvalidate_grafana_edge', GRAFANA_DOMAIN=domain,
                          GRAFANA_UPSTREAM=candidate, DEV_UPSTREAM=dev)
                self.assertEqual(r.returncode == 0, ok, r.stderr)

    def test_disabled_has_no_proxy_or_callback_logging(self):
        r = shell(FUNCTIONS + '\ngrafana_locations ""')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('return 503;', r.stdout)
        self.assertNotIn('proxy_pass', r.stdout)
        self.assertIn('access_log off;', r.stdout)

    @unittest.skipUnless(os.environ.get('BILLIT_TEST_NGINX_DOCKER') == '1',
                         '격리된 로컬 Docker 이미지로 실행할 때만 활성화')
    def test_nginx_team_proxy(self):
        # 게시·호스트 포트·운영 접근 없이 실제 Nginx에서 쿠키만 전달하고
        # 미설정·관리·비밀번호 경로를 막는지 검증한다.
        image = 'nginx:1.30.6-alpine'
        enabled = shell(FUNCTIONS + '\ngrafana_locations 127.0.0.1:18081')
        disabled = shell(FUNCTIONS + '\ngrafana_locations ""')
        self.assertEqual(enabled.returncode, 0, enabled.stderr)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'nginx.conf'
            path.write_text('''events {} http {
                map $http_upgrade $connection_upgrade { default upgrade; "" close; }
                server { listen 18081; location / {
                    return 200 "team:$host:$http_x_forwarded_proto:cookie=$http_cookie:auth=$http_authorization:user=$http_x_webauth_user:org=$http_x_grafana_org_id";
                } }
                server { listen 18080; ''' + enabled.stdout + ''' }
                server { listen 18082; ''' + disabled.stdout + ''' }
            }''')
            path.chmod(0o644)
            r = subprocess.run(['docker', 'run', '--rm', '-i', '--network', 'none',
                                '--entrypoint', 'sh', image, '-ec',
                                '''
                                cat > /tmp/test-nginx.conf
                                nginx -t -c /tmp/test-nginx.conf
                                nginx -c /tmp/test-nginx.conf
                                u=http://127.0.0.1:18080
                                got=$(wget -qO- --header='Authorization: Basic test' --header='X-WEBAUTH-USER: test' \
                                  --header='X-Grafana-Org-Id: 2' --header='Cookie: grafana_session=fixture' "$u/login/google?code=synthetic")
                                test "$got" = "team:grafana.billit.kr:https:cookie=grafana_session=fixture:auth=:user=:org=2"
                                for p in api/admin/settings metrics api/health debug/pprof user/password; do
                                  wget -SO- "$u/$p" 2>&1 | grep -q '404 Not Found'
                                done
                                wget -SO- --post-data='user=test' "$u/login" 2>&1 | grep -q '404 Not Found'
                                wget -SO- http://127.0.0.1:18082/login 2>&1 | grep -q '503 Service'
                                '''], input=path.read_text(), text=True, capture_output=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_dedicated_certificate_never_mutates_app_lineage(self):
        for cmd in ('check-grafana', 'issue-grafana'):
            with self.subTest(cmd=cmd), tempfile.TemporaryDirectory() as d:
                d = Path(d)
                old = d / 'nginx.conf'
                old.write_text('previous config')
                script = CERT.replace('. /srv/ject/app/edge.env', 'GRAFANA_DOMAIN=grafana.billit.kr')
                script = script.replace('/srv/ject/app/nginx/conf.d/ject.conf', str(old))
                script = script.replace('/opt/ject/bin/render-nginx.sh edge', f'echo new > {old}')
                script = f'set -- {cmd}\ndocker() {{ echo "$@"; }}\n' + script
                r = shell(script)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('--cert-name ject-grafana -d grafana.billit.kr', r.stdout)
                self.assertEqual('--dry-run' in r.stdout, cmd == 'check-grafana')
                self.assertEqual(old.read_text(), 'previous config' if cmd == 'check-grafana' else 'new\n')
                if cmd == 'issue-grafana':
                    old.write_text('previous config')
                    r = shell(script.replace('echo "$@";', 'echo "$@"; [[ "$*" != *"nginx -s reload" ]];'))
                    self.assertNotEqual(r.returncode, 0)
                    self.assertEqual(old.read_text(), 'previous config')


if __name__ == '__main__':
    unittest.main()
