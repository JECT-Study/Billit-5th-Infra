"""Local-only isolated integration test. No live Google, user data or credentials."""
import base64,json,os,pathlib,subprocess as sp,tempfile,time,uuid
root=pathlib.Path(__file__).resolve().parents[1]
p=root/'observability/team-grafana'
def call(*a,check=True,**kw): return sp.run(a,check=check,capture_output=True,text=True,**kw)
def enc(b): return base64.urlsafe_b64encode(b).decode().rstrip('=')
cfg=json.loads(sp.check_output(['docker','compose','-f',str(root/'compose/team-grafana.yaml'),'config','--no-env-resolution','--format','json'],env={**os.environ,'TEAM_GRAFANA_VOLUME':'synthetic-team-volume','TEAM_BE_READ_PASSWORD':'synthetic-proxy'}))['services']['team-grafana']['environment']
net='team-status-test-'+uuid.uuid4().hex[:9]; g=net+'-g'; t=net+'-id'
client='local-client'; local='http://fixture:8100'
cfg.update(GF_AUTH_GOOGLE_CLIENT_ID=client,GF_AUTH_GOOGLE_CLIENT_SECRET='test-placeholder',GF_AUTH_GOOGLE_AUTH_URL=local+'/authorize',GF_AUTH_GOOGLE_API_URL=local+'/userinfo',GF_AUTH_GOOGLE_TOKEN_URL=local+'/token',GF_AUTH_GOOGLE_JWK_SET_URL=local+'/jwks')
with tempfile.TemporaryDirectory(dir=pathlib.Path.cwd()) as tmp:
 d=pathlib.Path(tmp); f=d/'settings'; f.write_text('\n'.join(k+'='+v for k,v in cfg.items())+'\n')
 volume='ject-team-status-orgs-test-'+uuid.uuid4().hex[:12]
 roster=d/'roster.json';roster.write_text(json.dumps({'team':['team@example.invalid']+[f'viewer{i}@example.invalid' for i in range(4)],'be':[f'be{i}@example.invalid' for i in range(3)]}));roster.chmod(0o600)
 rendered=d/'rendered'
 call('python3',str(p/'render-dashboards.py'),str(rendered))
 key=d/'signing';key.write_text(os.urandom(32).hex());key.chmod(0o444)
 rsa=d/'synthetic.pem'; call('openssl','genrsa','-out',str(rsa),'2048')
 n=int(call('openssl','rsa','-in',str(rsa),'-modulus','-noout').stdout.strip().split('=')[1],16)
 jwks={'keys':[{'kty':'RSA','kid':'test-key','alg':'RS256','use':'sig','e':'AQAB','n':enc(n.to_bytes(256,'big'))}]}
 (d/'jwks.json').write_text(json.dumps(jwks)); token={}; ts=int(time.time())
 for case,email,verified in [('team','team@example.invalid',True),('personal','viewer0@example.invalid',True),('be','be0@example.invalid',True),('other','other@example.invalid',True),('unverified','team@example.invalid',False)]:
  hd=enc(json.dumps({'alg':'RS256','kid':'test-key'}).encode()); payload={'iss':local,'iat':ts,'exp':ts+300,'aud':client,'sub':case,'email':email,'email_verified':verified,'name':'test'}
  data=(hd+'.'+enc(json.dumps(payload).encode())).encode()
  sig=sp.check_output(['openssl','dgst','-sha256','-sign',str(rsa)],input=data)
  token[case]=data.decode()+'.'+enc(sig)
 (d/'tokens.json').write_text(json.dumps(token)); rsa.unlink(); f.chmod(0o600)
 (d/'idp.py').write_text('''from http.server import BaseHTTPRequestHandler,HTTPServer
from urllib.parse import parse_qs
import json
class IdP(BaseHTTPRequestHandler):
 def log_message(self,*args): pass
 def output(self,data):
  self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers(); self.wfile.write(json.dumps(data).encode())
 def do_GET(self):
  if self.path=='/jwks': self.output(json.load(open('/fixture/jwks.json')))
  else: self.send_error(404)
 def do_POST(self):
  data=parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
  token=json.load(open('/fixture/tokens.json'))[data['code'][0]]
  self.output({'access_token':'fixture-only','token_type':'Bearer','expires_in':120,'id_token':token})
HTTPServer(('0.0.0.0',8100),IdP).serve_forever()
''')
 (d/'client.py').write_text('''import http.client,http.cookies,json,sys,time,urllib.parse as url
def req(path,jar=None,method='GET',org=None):
 if jar is None: jar={}
 c=http.client.HTTPConnection('team-grafana:3000',timeout=7); c.request(method,path,headers={'Host':'grafana.billit.kr','Cookie':'; '.join(k+'='+v for k,v in jar.items()),'X-Forwarded-Proto':'https',**({'X-Grafana-Org-Id':str(org)} if org else {})})
 r=c.getresponse(); body=r.read(); c.close()
 for key,line in r.getheaders():
  if key.lower()=='set-cookie':
   cookie=http.cookies.SimpleCookie(); cookie.load(line)
   for k,v in cookie.items(): jar[k]=v.value
 return r.status,dict((k.lower(),v) for k,v in r.getheaders()),body
assert req('/api/user',{})[0]==401
for case in ('other','unverified','team','personal','be'):
 jar={}; st,h,_=req('/login/google',jar); q=url.parse_qs(url.urlsplit(h['location']).query); assert q['code_challenge_method']==['S256']
 st,h,_=req('/login/google?'+url.urlencode({'code':case,'state':q['state'][0]}),jar)
 st,h,body=req('/api/user',jar)
 if case in ('other','unverified'):
  print(case,st,flush=True); assert st==401; continue
 assert st==200,(st,body[:170]); user=json.loads(body)
 orgs=json.loads(req('/api/user/orgs',jar)[2])
 roles={o['orgId']:o['role'] for o in orgs}; print(case,'serverAdmin',user['isGrafanaAdmin'],'orgs',roles,flush=True)
 assert not user['isGrafanaAdmin'] and roles==({1:'Viewer',2:'Editor'} if case=='be' else {1:'Viewer'})
 def uids(path): return {x['uid'] for x in json.loads(req(path,jar)[2])}
 home=req('/api/dashboards/home',jar); result=json.loads(home[2]); assert home[0]==200 and ('ject-overview' in str(result.get('redirectUri','')) or result.get('dashboard',{}).get('uid')=='ject-overview'),(home[0],list(result))
 assert uids('/api/datasources')=={'prom','loki'}
 assert uids('/api/search?type=dash-db')=={'ject-overview','ject-app'}
 assert req('/api/dashboards/uid/ject-logs',jar)[0] in (403,404)
 assert req('/api/datasources/uid/be-loki',jar)[0] in (403,404)
 selected=req('/api/dashboards/uid/ject-logs',jar,org=2)[0]
 assert selected==200 if case=='be' else selected in (401,403,404),selected
 change=req('/api/user/using/2',jar,'POST')[0]
 if case=='be':
  assert change==200,change
  home=req('/api/dashboards/home',jar); result=json.loads(home[2]); assert home[0]==200 and ('ject-overview' in str(result.get('redirectUri','')) or result.get('dashboard',{}).get('uid')=='ject-overview'),(home[0],list(result))
  assert uids('/api/datasources')=={'be-prom','be-loki'}
  assert uids('/api/search?type=dash-db')=={'ject-overview','ject-app','ject-logs'}
  assert req('/api/dashboards/uid/ject-logs',jar)[0]==200
 else: assert change in (401,403,404),change
 print(case,'dashboard and org switch verified',flush=True)

''')
 call('docker','network','create','--internal',net)
 try:
  r=call('python3',str(p/'bootstrap-orgs.py'),'--roster',str(roster),'--volume',volume,'--signing-key',str(key),'--dashboards',str(rendered)); print(r.stdout,flush=True)
  call('docker','run','-d','--pull=never','--name',t,'--network',net,'--network-alias','fixture','-v',f'{d}:/fixture:ro','python:3.12-slim','python','/fixture/idp.py')
  call('docker','run','-d','--pull=never','--name',g,'--network',net,'--network-alias','team-grafana','--memory','512m','--env-file',str(f),'-v',f'{key}:/run/secrets/signing-key:ro','-v',f'{p}/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro','-v',f'{p}/provisioning/datasources:/etc/grafana/provisioning/datasources:ro','-v',f'{rendered}:/var/lib/grafana/team-status-dashboards:ro','-v',volume+':/var/lib/grafana','grafana/grafana:13.2.4')
  for _ in range(90):
   if call('docker','exec',g,'wget','-qO','/dev/null','http://127.0.0.1:3000/api/health',check=False).returncode==0: break
   time.sleep(1)
  r=call('docker','exec',t,'python','/fixture/client.py',check=False); print(r.stdout,flush=True)
  if r.returncode:
   idp_log=call('docker','logs','--tail','12',t); print(idp_log.stdout,idp_log.stderr); logs=call('docker','logs','--tail','25',g); print('\n'.join(x.split(' error=')[0][:330] for x in logs.stdout.splitlines() if 'level=error' in x or 'level=warn' in x)); raise RuntimeError(r.stderr[:1700])
 finally:
  for name in (g,t): call('docker','stop','-t','3',name,check=False); call('docker','rm','-v',name,check=False)
  call('docker','network','rm',net,check=False)
  call('docker','volume','rm',volume,check=False)
