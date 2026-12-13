"""Read saved phase records and bounded error excerpts; never rerun tests or builds."""
import json
from transport import WORK,ROOT,inside,jump

def main():
 result=dict(stage='faststart_saved_diagnostics',read_only=True,test_relaunched=False)
 for name in ['prepare-state.json','deployment-state.json','benchmark-state.json']:
  p=WORK/name
  if p.is_file():result[name]=json.loads(p.read_text(encoding='utf-8'))
 code='''import json,pathlib
root=pathlib.Path(ROOT_VALUE)
rows=[]
for name in ['prepare-result.json','faststart/prepare-result.json','runtime-verified.json']:
 p=root/name
 if p.is_file():rows.append(dict(path=name,record=json.loads(p.read_text())))
logs=[]
paths=[root/'faststart/host-build.log',root/'faststart/workspace-build.log',root/'faststart/native-cache-key-build.log',*sorted((root/'faststart/jit').glob('offline-*/build.log'))]
for p in paths:
 if p.is_file():
  lines=p.read_text(errors='replace').splitlines()
  errors=[line[:700] for line in lines if any(k in line for k in ['error:','fatal error:','RuntimeError','AssertionError'])][:5]
  if errors:logs.append(dict(path=str(p),errors=errors,tail=[s[:700] for s in lines[-3:]]))
print(json.dumps(dict(records=rows,error_logs=logs)))
'''.replace('ROOT_VALUE',repr(ROOT))
 try:result['container57']=inside('7.248.102.57',code,40)
 except Exception as e:result['container_read_error']=str(e)[-1800:]
 code='import pathlib,json\np=pathlib.Path('+repr(ROOT+'/deployment-state.json')+')\nprint(json.dumps(json.loads(p.read_text()) if p.is_file() else dict(exists=False)))\n'
 try:result['bastion_deployment']=jump(code,20)
 except Exception as e:result['deployment_read_error']=str(e)[-1200:]
 payload=json.dumps(result);assert len(payload.encode())<60000
 print(payload)

if __name__=='__main__':main()
