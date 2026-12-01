# Copyright (c) 2026 TileXR Project.
# Bounded read-only 1 MiB CDN probes, with no checkpoint or proxy configuration changes.
import ast,base64,hashlib,json,shlex,ssl,subprocess,tempfile,time,urllib.parse,urllib.request,zlib
from pathlib import Path
base=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742'
report={'task_id':'glm52-prefill-native-cdn-probe','iteration':1,'read_only':True,'checkpoint_writes_requested':False,'kernel_launch_requested':False,'status':'OBSERVED'}
try:
    manifest=(base/'glm52-route-modelscope_api.metadata').read_bytes()
    assert hashlib.sha256(manifest).hexdigest()=='59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
    entry=next(e for e in json.loads(manifest)['Data']['Files'] if e['Path']=='quant_model_weights-00004-of-00099.safetensors')
    original='https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/'+entry['Revision']+'/'+entry['Path']
    request=urllib.request.Request(original,headers={'Range':'bytes=0-1048575','Accept-Encoding':'identity'})
    with urllib.request.urlopen(request,context=ssl._create_unverified_context(),timeout=25) as response:
        body=response.read(1048577)
        assert response.status==206 and response.headers.get('Content-Range')=='bytes 0-1048575/'+str(entry['Size']) and len(body)==1048576
        url=response.geturl()
    assert urllib.parse.urlparse(url).scheme=='https' and urllib.parse.urlparse(url).hostname.endswith('.modelscope.cn')
    proof={'url':url,'size':entry['Size'],'prefix_sha256':hashlib.sha256(body).hexdigest()}
    report['windows']={'status':'PASS','bytes':len(body),'prefix_sha256':proof['prefix_sha256'],'redirect_host':urllib.parse.urlparse(url).hostname,'tls_verification':False}
    code=(base/'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(code).hexdigest()=='4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
    settings={}
    for node in ast.parse(code).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('HOST','KEY'):settings[target.id]=ast.literal_eval(node.value)
    worker='''import hashlib,json,re,ssl,sys,time,urllib.request
p=json.loads(sys.argv[1]);route=sys.argv[2];started=time.monotonic()
r={'route':route,'status':'UNAVAILABLE','kernel_launch_requested':False,'checkpoint_writes_requested':False,'tls_verification':False}
try:
 proxy={} if route=='direct' else {'http':'http://proxyuk.huawei.com:8080','https':'http://proxyuk.huawei.com:8080'}
 opener=urllib.request.build_opener(urllib.request.ProxyHandler(proxy),urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
 req=urllib.request.Request(p['url'],headers={'Range':'bytes=0-1048575','Accept-Encoding':'identity'})
 with opener.open(req,timeout=12) as response:
  data=response.read(1048577);r.update({'http_status':response.status,'bytes':len(data)})
  assert response.status==206 and response.headers.get('Content-Range')=='bytes 0-1048575/'+str(p['size'])
 assert len(data)==1048576 and hashlib.sha256(data).hexdigest()==p['prefix_sha256']
 r.update({'status':'PASS','prefix_matches':True})
except Exception as error:
 reason=getattr(error,'reason',error);match=re.search(r'tunnel connection failed:\\s*(\\d{3})',str(reason),re.I)
 r.update({'error_class':type(error).__name__,'reason_class':type(reason).__name__,'http_status':getattr(error,'code',None),'errno':getattr(reason,'errno',None),'tunnel_status':int(match[1]) if match else None})
r['seconds']=round(time.monotonic()-started,3)
print(json.dumps(r))
'''
    parent='''import concurrent.futures,json,subprocess,sys
proof=sys.argv[1]
worker=WORKER

def check(route):
 try:
  p=subprocess.run([sys.executable,'-I','-B','-c',worker,proof,route],capture_output=True,text=True,timeout=20)
  return json.loads(p.stdout) if p.returncode==0 else {'route':route,'status':'UNKNOWN','exit_code':p.returncode}
 except subprocess.TimeoutExpired:return {'route':route,'status':'TIMEOUT','timeout_seconds':20}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(check,['direct','corporate_proxy']))
print(json.dumps({'read_only':True,'kernel_launch_requested':False,'routes':rows}))
'''.replace('WORKER',repr(worker))
    encoded=base64.b64encode(zlib.compress(parent.encode(),9)).decode()
    launcher='import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(encoded)+')))'
    command=['ssh','-T','-n','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=no','-o','ConnectTimeout=10','-i',settings['KEY'],'-p','31815',settings['HOST'],'python3 -c '+shlex.quote(launcher)+' '+shlex.quote(json.dumps(proof))]
    process=subprocess.run(command,capture_output=True,text=True,timeout=45)
    report['ssh_exit_code']=process.returncode
    if process.returncode==0:report['native']=json.loads(process.stdout)
    else:report['native']={'status':'UNKNOWN'}
except Exception as error:report.update({'status':'INCOMPLETE','error_class':type(error).__name__,'http_status':getattr(error,'code',None)})
progress=base/'glm52-prefill-download-weights-4.json'
if progress.is_file():
    state=json.loads(progress.read_text());report['weight_download']={k:state[k] for k in ['status','verified_files','verified_bytes','expected_bytes','network_retries','active','failures','updated_unix'] if k in state}
(base/'glm52-prefill-native-cdn-probe-1.json').write_text(json.dumps(report))
output=json.dumps(report)
assert len(output.encode())<12000
print(output)
