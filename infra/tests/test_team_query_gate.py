"""Verify the shared-org query and response contracts without real production data."""
import http.client
import socket
import stat
import tempfile
import importlib.util
import json
from pathlib import Path
import threading
import time
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch

INFRA = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('team_query_gate', INFRA / 'observability/team-grafana/query-gate/gate.py')
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class QueryPolicy(unittest.TestCase):
    def test_all_existing_panel_targets_on_reviewed_list(self):
        seen = {'prom':set(), 'loki':set()}
        for name in ('overview', 'app'):
            data = json.loads((INFRA / ('observability/grafana/dashboards/ject-'+name+'.json')).read_text())
            for panel in data['panels']:
                for target in panel.get('targets',[]):
                    source = {'loki':'loki','prometheus':'prom'}[target['datasource']['type']]
                    expr = target['expr']
                    seen[source].add(expr)
                    for host in ['dev','prod-app','(prod-app|dev)','.*']:
                        resolved = expr.replace('$host',host).replace('$__auto','30s').replace('$__range','6h')
                        self.assertTrue(gate.checked_query(source,resolved))
        self.assertEqual(seen['loki'],set(gate.ALLOWED['loki']))
        self.assertEqual(seen['prom']|{gate.ALERT_EXPR},set(gate.ALLOWED['prom']))

    def test_report_paths_bucketed_before_ranking(self):
        original = next(q for q in gate.ALLOWED['loki'] if 'sum by(path, status)' in q)
        upstream = gate.checked_query('loki',original.replace('$host','dev').replace('$__range','5m'))
        self.assertIn(gate.PATH_STAGE+' [5m]',upstream)
        self.assertIn('{{else}}other{{end}}',upstream)

    def test_bounded_time_and_unrelated_requests_rejected(self):
        t=int(time.time())-180
        port,path=gate.prepare('/prom/api/v1/query_range',{'query':'probe_success','start':str(t-120),'end':str(t),'step':'30s','extra':'ignored'})
        self.assertEqual(port,9090)
        self.assertNotIn('extra',parse_qs(urlsplit(path).query))
        q=gate.ALLOWED['loki'][0].replace('$__auto','10s').replace('$host','dev')
        port,path=gate.prepare('/loki/loki/api/v1/query_range',{'query':q,'start':str((t-120)*10**9),'end':str(t*10**9),'step':'30'})
        self.assertEqual(port,3100)
        for p,f in [('/prom/api/v1/query',{'query':'up'}),
                    ('/loki/loki/api/v1/query',{'query':'{service="nginx"}'}),
                    ('/loki/loki/api/v1/tail',{}),('/prom/api/v1/series',{}),
                    ('/prom/api/v1/query_range',{'query':'probe_success','start':str(t-15*86400),'end':str(t),'step':'30'}),
                    ('/prom/api/v1/query_range',{'query':'probe_success','start':str(t-86400),'end':str(t),'step':'.1'})]:
            with self.subTest(path=p), self.assertRaises(gate.Denied):
                gate.prepare(p,f)
        original=next(q for q in gate.ALLOWED['loki'] if '$__range' in q)
        for h,w in [('.*','999d'),('unknown','6h')]:
            with self.assertRaises(gate.Denied):
                gate.checked_query('loki',original.replace('$host',h).replace('$__range',w))

    def test_only_numeric_samples_safe_labels_and_no_raw_upstream_metadata(self):
        self.assertEqual(gate.labels({'target':'team-grafana'}), {'target':'team-grafana'})
        body={'status':'success','warnings':['internal'], 'data':{'stats':{'text':'internal'}, 'resultType':'matrix',
                'result':[{'metric':{'host':'dev','path':'/invitations/synthetic?query=example','status':'200','instance':'internal'},
                           'values':[[123,'2'],[124,'NaN']],'exemplars':['internal']}]}}
        safe=gate.clean(body)
        self.assertEqual(safe,{'status':'success','data':{'resultType':'matrix','result':[{'metric':{'host':'dev','status':'200','path':'other'},'values':[[123,'2'],[124,'NaN']]}]}})
        body['data']['result'][0]['values'][0][1]='non-numeric'
        with self.assertRaises(ValueError): gate.clean(body)
        body['data']['resultType']='streams'
        with self.assertRaises(ValueError): gate.clean(body)


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


class HTTPContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir='/tmp')
        self.root=Path(self.tmp.name)
        self.s=gate.listen(self.root)
        self.path=self.root/'proxy/gate.sock'
        self.t=threading.Thread(target=self.s.serve_forever,daemon=True);self.t.start()
        self.c=UnixHTTP(str(self.path),timeout=4)

    def tearDown(self):
        self.c.close(); self.s.shutdown(); self.s.server_close(); self.t.join(); self.tmp.cleanup()

    def send(self,method,path,**kw):
        self.c.request(method,path,**kw)
        r=self.c.getresponse()
        return r.status,json.loads(r.read())

    def test_get_post_and_only_fixed_upstream_request(self):
        values={'query':'probe_success'}
        with patch.object(gate,'upstream',return_value={'status':'success'}) as fn:
            for method in ['GET','POST']:
                kw={} if method=='GET' else {'body':urlencode(values),'headers':{'Content-Type':'application/x-www-form-urlencoded'}}
                path='/prom/api/v1/query'+('?'+urlencode(values) if method=='GET' else '')
                self.assertEqual(self.send(method,path,**kw),(200,{'status':'success'}))
                self.assertEqual(fn.call_args.args,(9090, '/api/v1/query?query=probe_success'))
            self.assertEqual(self.send('GET','/prom/api/v1/label/host/values')[1]['data'],['dev','prod-app'])
            self.assertEqual(self.send('GET','/loki/loki/api/v1/query?query=random')[0],403)
            self.assertEqual(fn.call_count,2)

    def test_socket_modes_and_refusal_to_replace_live_service(self):
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode),0o700)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode),0o755)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o666)
        self.assertEqual(self.s.socket.family,socket.AF_UNIX)
        with self.assertRaisesRegex(RuntimeError,'already active'):
            gate.listen(self.root)
        self.assertEqual(self.send('GET','/prom/api/v1/label/host/values')[0],200)

    def test_restart_preserves_directory_for_relay_bind_mount(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as d:
            root=Path(d)
            with gate.listen(root): pass
            before=(root/'proxy').stat().st_ino
            with gate.listen(root):
                self.assertEqual((root/'proxy').stat().st_ino,before)

    def test_stale_non_socket_or_open_parent_rejected(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as d:
            root=Path(d);path=gate.private_socket(root);path.write_text('keep')
            with self.assertRaises(PermissionError):gate.listen(root)
            self.assertEqual(path.read_text(),'keep')
            path.unlink();path.symlink_to('/dev/null')
            with self.assertRaises(PermissionError):gate.listen(root)
            root.chmod(0o755)
            with self.assertRaises(PermissionError):gate.listen(root)

    def test_systemd_dynamic_user_private_link_contract(self):
        from types import SimpleNamespace
        root=Path('/run/ject-team-query-gate')
        link=SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_uid=0)
        target=SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=gate.os.geteuid())
        child=SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=gate.os.geteuid())
        for path,uid,to in [(root,10,'private/ject-team-query-gate'),
                            (root,0,'private/other'),(Path('/tmp/ject-team-query-gate'),0,'private/ject-team-query-gate')]:
            with patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=link.st_mode,st_uid=uid)), patch.object(gate.os,'readlink',return_value=to), self.assertRaises(PermissionError):
                gate.private_socket(path)
        with patch.object(Path,'lstat',side_effect=[link,target,child,FileNotFoundError()]), patch.object(gate.os,'readlink',return_value='private/ject-team-query-gate'), patch.object(Path,'mkdir'), patch.object(Path,'chmod'):
            self.assertEqual(gate.private_socket(root),root/'proxy/gate.sock')
        with patch.object(Path,'lstat',side_effect=[link,link]), patch.object(gate.os,'readlink',return_value='private/ject-team-query-gate'), self.assertRaises(PermissionError):
            gate.private_socket(root)
