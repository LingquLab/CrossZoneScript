# Copyright (c) 2026 TileXR Project.
# Inspect GLM model locations and fetch bounded dependency metadata without loading an NPU.
import hashlib,json,os,pathlib,platform,re,ssl,subprocess,sys,time,urllib.request
P=pathlib.Path
cache=P('/home/ma-user/.cache/glm52-prefill-f0e03742');cache.mkdir(parents=True,exist_ok=True)
r={'read_only_host_checks':True,'kernel_launch_requested':False,'python':sys.version.split()[0],'libc':platform.libc_ver(),'toolkits':[p.name for p in P('/usr/local/Ascend').glob('cann-*')],'model_candidates':[],'metadata_requests':[]}
for f in [P('/usr/local/Ascend/driver/version.info'),P('/etc/os-release')]:
 if f.is_file():r[f.name]=[line for line in f.read_text(errors='replace').splitlines() if re.match(r'^(Driver|Version|Innerversion|PRETTY_NAME|ID|VERSION_ID)\s*=',line)][:8]
roots=[P(x) for x in ['/home/ma-user/modelarts','/home/ma-user/work','/home/ma-user/models','/home/ma-user/model','/data','/mnt','/cache','/workspace','/home/glm52-a5'] if P(x).is_dir()]
for folder in ['/home/ma-user/.cache/modelscope/hub','/home/ma-user/.cache/huggingface/hub']:
 if P(folder).is_dir():roots.extend(p for p in P(folder).iterdir() if p.is_dir() and ('glm' in p.name.lower() or p.name=='models'))
r['searched_roots']=[str(p) for p in roots];started=time.monotonic();budget=3000
for root in roots:
 for cur,dirs,files in os.walk(root,followlinks=False):
  budget-=1;p=P(cur);depth=len(p.relative_to(root).parts)
  dirs[:]=[d for d in dirs if d not in ('anaconda3','miniconda3','.git','site-packages','node_modules','__pycache__','.venv','image-cache','image-blobs')]
  if depth>=6:dirs[:]=[]
  if 'config.json' in files:
   try:
    cfg=json.loads((p/'config.json').read_text());modeltype=str(cfg.get('model_type',''));arch=cfg.get('architectures',[])
    if 'glm' in modeltype.lower() or 'glm' in str(arch).lower():
     item={'path':str(p),'model_type':modeltype,'architectures':arch,'vocab_size':cfg.get('vocab_size')}
     for name in ['quant_model_weights.safetensors.index.json','model.safetensors.index.json']:
      if name in files:
       index=json.loads((p/name).read_text());shards=set(index.get('weight_map',{}).values());item['index']={'shards':len(shards),'present':sum((p/s).is_file() for s in shards),'bytes':index.get('metadata',{}).get('total_size')}
     r['model_candidates'].append(item)
   except (ValueError,OSError):pass
  if budget<=0 or time.monotonic()-started>20:break
 if budget<=0 or time.monotonic()-started>20:break
r['search_budget_remaining']=budget
r['model_candidates']=r['model_candidates'][:16]
urls=[('modelscope','https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/repo/files?Recursive=true&Revision=master'),('ascend_wheels','https://mirrors.huaweicloud.com/ascend/repos/pypi/vllm-ascend/'),('cpu_torch','https://download.pytorch.org/whl/cpu/torch/')]
context=ssl._create_unverified_context()
for name,url in urls:
 result={'name':name,'tls_verification':'disabled for this authorized download request only'}
 try:
  with urllib.request.urlopen(url,context=context,timeout=20) as response:data=response.read(4000001);result['http_status']=response.status
  assert len(data)<=4000000,'metadata too large';(cache/(name+'-metadata.txt')).write_bytes(data);result['bytes']=len(data);result['sha256']=hashlib.sha256(data).hexdigest()
  if name=='modelscope':
   doc=json.loads(data);entries=doc.get('Data',{}).get('Files',[]);blobs=[e for e in entries if e.get('Type')=='blob'];result.update({'file_count':len(blobs),'total_bytes':sum(e.get('Size',0) for e in blobs),'shard_count':sum(str(e.get('Path','')).endswith('.safetensors') for e in blobs),'all_sha256_present':bool(blobs) and all(e.get('Sha256') for e in blobs)})
  else:
   from html.parser import HTMLParser
   class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
     if tag=='a':self.links.extend(v for k,v in attrs if k=='href' and v)
   parser=Links();parser.feed(data.decode(errors='replace'))
   selected=[x.split('/')[-1].split('#')[0].split('?')[0] for x in parser.links if ('0.30.0' in x if name=='ascend_wheels' else '2.10.0' in x) and ('aarch64' in x or 'ascend' in x.lower())];result['matching_links']=sorted(set(selected))[:16]
 except Exception as e:
  result['error_class']=type(e).__name__;result['http_status']=getattr(e,'code',None)
 r['metadata_requests'].append(result)
(cache/'source-check-result-2.json').write_text(json.dumps(r))
print(json.dumps(r))
