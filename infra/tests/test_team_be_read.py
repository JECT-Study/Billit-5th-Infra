"""BE datasource의 인증·고정 경로·내부 자격 증명 미전달을 무해한 합성 응답으로 검증한다."""
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest

CFG = Path(__file__).resolve().parents[1] / 'observability/team-grafana/be-read.conf'
IMAGE = 'nginx:1.30.6-alpine'


@unittest.skipUnless(os.environ.get('BILLIT_TEST_NGINX_DOCKER') == '1', '격리 Docker 실행 선택')
class TeamBeReadTest(unittest.TestCase):
    def test_read_contract(self):
        ident = 'be-read-test-' + secrets.token_hex(5)
        net, proxy, backend = (ident+x for x in ('-net','-proxy','-source'))
        def docker(*args, check=True, stdin=None):
            return subprocess.run(['docker',*args],check=check,input=stdin,capture_output=True,text=True).stdout.strip()
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
            src=Path(tmp)/'source.conf'; auth=Path(tmp)/'users'
            src.write_text('server { listen 9090; listen 3100; location / { return 200 "$uri|$arg_query|$http_authorization"; } }')
            password=secrets.token_hex(16)
            hashed=subprocess.check_output(['openssl','passwd','-6','-stdin'],input=password+'\n',text=True).strip()
            auth.write_text('team-be-reader:'+hashed+'\n');auth.chmod(0o644)
            docker('network','create','--internal',net)
            try:
                docker('run','--detach','--pull','never','--network',net,'--network-alias','prometheus','--network-alias','loki','--name',backend,
                       '-v',f'{src}:/etc/nginx/conf.d/default.conf:ro',IMAGE)
                docker('run','--detach','--pull','never','--network',net,'--name',proxy,
                       '-v',f'{CFG}:/etc/nginx/conf.d/default.conf:ro','-v',f'{auth}:/etc/nginx/team-be.htpasswd:ro',IMAGE)
                def get(path, *args):
                    return docker('exec',proxy,'curl','--retry','3','--retry-connrefused','-sS','-w','|%{http_code}',*args,'http://127.0.0.1:9192'+path)
                for prefix,url in [('prom','/api/v1/query'),('loki','/loki/api/v1/query_range')]:
                    self.assertTrue(get('/'+prefix+url).endswith('|401'))
                    self.assertEqual(get('/'+prefix+url+'?query=sample','-u','team-be-reader:'+password),url+'|sample||200')
                for path in ['/loki/loki/api/v1/push','/prom/api/v1/admin/tsdb/snapshot','/metrics']:
                    self.assertTrue(get(path,'-u','team-be-reader:'+password).endswith('|404'))
            finally:
                docker('rm','-f',proxy,backend,check=False)
                docker('network','rm',net,check=False)
