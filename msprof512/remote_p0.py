"""Bounded read-only discovery. No profiler collection or device task launch."""
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import stat
import subprocess
import time

ROOT=pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
CANN=pathlib.Path('/usr/local/Ascend/cann-9.2.T550')

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,a): p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')

def run(p,name,argv,timeout=35):
    try:
        r=subprocess.run(argv,capture_output=True,timeout=timeout)
        code=r.returncode;stdout=r.stdout;stderr=r.stderr
    except (OSError,subprocess.TimeoutExpired) as e:
        code=-1;stdout=getattr(e,'stdout',None) or b'';stderr=str(e).encode()
    (p/(name+'.stdout.log')).write_bytes(stdout)
    (p/(name+'.stderr.log')).write_bytes(stderr)
    save(p/(name+'.receipt.json'),dict(argv=argv,exit_code=code,finished_epoch=time.time(),
        stdout_sha256=sha(p/(name+'.stdout.log')),stderr_sha256=sha(p/(name+'.stderr.log'))))
    return code,(stdout+b'\n'+stderr).decode(errors='replace')

def commands(value,out,budget):
    if budget[0]<=0 or len(out)>=4:return
    budget[0]-=1
    if isinstance(value,dict):
        for k,v in value.items():
            if k in ('argv','command','cmd') and isinstance(v,(str,list)):
                text=json.dumps(v,ensure_ascii=True)
                if len(text)<3000 and any(x in text for x in ('/host','kernel.bin','batch_probe','sdma_bench')):
                    out.append(v)
            if isinstance(v,(dict,list)):commands(v,out,budget)
    elif isinstance(value,list):
        for v in value[:12]:
            if isinstance(v,(dict,list)):commands(v,out,budget)

def artifacts():
    out=[]
    if not ROOT.is_dir():return out
    prefixes=('rr32-','payload-sweep-','fourstage-','batch128-','batch-sweep-','three-step-','multiaiv')
    for d in sorted(ROOT.iterdir()):
        if not d.is_dir() or not d.name.startswith(prefixes):continue
        row=dict(directory=str(d),binaries=[],records=[])
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.stat().st_size>50*1024*1024:continue
            if f.name in ('host','kernel.bin','main','sdma_bench','batch_probe') or (os.access(f,os.X_OK) and f.suffix==''):
                with f.open('rb') as stream:magic=stream.read(4)
                if magic==b'\x7fELF':row['binaries'].append(dict(name=f.name,bytes=f.stat().st_size,sha256=sha(f)))
        candidates=[d/n for n in ('PLAN.json','STAGE1.json','RESULTS.json','FINAL_200K_RESULTS.json',
            'FINAL_BATCH_SWEEP_RESULTS.json','execution-provenance.json') if (d/n).is_file()]
        candidates += sorted(d.glob('*.command.json'))[:2]
        for f in candidates[:8]:
            if f.stat().st_size>15*1024*1024:continue
            try:a=json.loads(f.read_text())
            except (ValueError,OSError):continue
            calls=[];commands(a,calls,[400])
            keys=list(a)[:18] if isinstance(a,dict) else []
            fields={k:v for k,v in a.items() if k in ('workers','channels','main_workers','warm_workers','total_requests',
                'total_copies','requests_per_channel','bytes','size','sizes','stride','window','batch_total_sqes') and isinstance(v,(int,float,str,list))} if isinstance(a,dict) else {}
            row['records'].append(dict(name=f.name,sha256=sha(f),top_keys=keys,configuration=fields,runtime_commands=calls))
        out.append(row)
    return out

def main(config,gate_source):
    port=int(config['port']);assert port in (31537,30162)
    if port==31537:assert socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    p=ROOT/'msprof-512b-20261224'/('P0-port%d'%port);p.mkdir(parents=True,exist_ok=True)
    record=p/('P0-port%d.json'%port)
    if record.exists():
        a=json.loads(record.read_text())
        a['artifact_inventory']=[dict(directory=x['directory'],binaries=x['binaries']) for x in a['artifact_inventory']]
        print(json.dumps(dict(reused_read_only_p0=True,port=port,summary=a,archive_sha256=sha(record))),flush=True);return
    ns={};exec(compile(gate_source,'retained_inventory_parser.py','exec'),ns)
    os.environ['PATH']=str(CANN/'tools/profiler/bin')+':'+str(CANN/'bin')+':'+os.environ.get('PATH','')
    rc,npu=run(p,'p0-npu-smi',['npu-smi','info'])
    gate=ns['inventory'](npu,rc)
    permissions=[]
    for name in ('/dev/davinci1','/dev/davinci_manager','/dev/devmm_svm','/dev/hisi_hdc'):
        f=pathlib.Path(name)
        if f.exists():
            s=f.stat();permissions.append(dict(path=name,mode=stat.filemode(s.st_mode),uid=s.st_uid,gid=s.st_gid,
                readable=os.access(f,os.R_OK),writable=os.access(f,os.W_OK)))
        else:permissions.append(dict(path=name,exists=False))
    status=pathlib.Path('/proc/self/status').read_text()
    capabilities={k:v.strip() for k,v in re.findall(r'^(Cap\w+):\s*(\S+)',status,re.M)}
    perf=pathlib.Path('/proc/sys/kernel/perf_event_paranoid')
    executable=shutil.which('msprof')
    if not executable:
        found=[]
        for root,dirs,files in os.walk(CANN):
            if len(pathlib.Path(root).relative_to(CANN).parts)>5:dirs[:]=[];continue
            if 'msprof' in files:found.append(str(pathlib.Path(root)/'msprof'))
        executable=next((s for s in found if os.access(s,os.X_OK)),None)
    helptext='';help_rc=None;version_rc=None;version=''
    if executable:
        help_rc,helptext=run(p,'p0-msprof-help',[executable,'--help'])
        version_rc,version=run(p,'p0-msprof-version',[executable,'--version'])
    selected=[]
    terms=r'aic[-_ ]?metrics|ai[-_ ]?core|pipe|scalar|mte[23]|stars|acsq|sdma|task[-_ ]?time|hardware[-_ ]?mem|runtime[-_ ]?api|hccl|kernel[-_ ]?name|devices|application|export|analy|profiling[-_ ]?interval|duration|delay|sys[-_ ]?sampling'
    lines=helptext.splitlines()
    for i,line in enumerate(lines):
        if re.search(terms,line,re.I):
            for extra in lines[i:min(i+2,len(lines))]:
                clean=re.sub(r'\x1b\[[0-9;]*m','',extra).strip()
                if clean and clean[:240] not in selected:selected.append(clean[:240])
    source=artifacts()
    save(p/'P0_artifacts.json',source)
    toolfiles=[]
    profiler=CANN/'tools/profiler'
    if profiler.is_dir():
        for root,dirs,files in os.walk(profiler):
            if len(pathlib.Path(root).relative_to(profiler).parts)>5:dirs[:]=[];continue
            for name in files:
                if re.search(r'(sdma|stars|acsq|pipe|pmu|metric|sqlite|op_summary)',name,re.I):
                    toolfiles.append(str((pathlib.Path(root)/name).relative_to(CANN)))
                    if len(toolfiles)>=45:break
            if len(toolfiles)>=45:break
    a=dict(port=port,hostname=socket.gethostname(),read_only=True,no_device_work_launched=True,
        uid=os.getuid(),gid=os.getgid(),cann=str(CANN),cann_resolved=str(CANN.resolve()),
        device_permissions=permissions,process_capabilities=capabilities,
        perf_event_paranoid=perf.read_text().strip() if perf.exists() else None,
        msprof=executable,msprof_sha256=sha(pathlib.Path(executable)) if executable else None,
        help_exit_code=help_rc,version_exit_code=version_rc,version_output=version.strip()[:600],
        advertised_options_excerpt=selected[:48],profiler_related_installed_files=toolfiles,
        selected_device=1,selected_state=gate['selected_state'],idle_devices=gate['idle_devices'],
        indeterminate_devices=gate['indeterminate_devices'],
        process_counts=[len(x['processes']) for x in gate['cards']],
        npu_version_header=npu.splitlines()[:3],
        npu_model_rows=[s for s in npu.splitlines() if re.search(r'\|\s*\d+\s*\|\s*Ascend',s)][:2],
        hardware_tables_collected=False,actual_hardware_fields='UNOBSERVED_UNTIL_P1',
        artifact_inventory=source,archive_directory=str(p))
    save(record,a)
    exported=dict(a)
    summary=[]
    for row in source:
        calls=[]
        for item in row['records']:
            calls.extend(item['runtime_commands'])
        summary.append(dict(directory=row['directory'],binaries=row['binaries'],
            records=[dict(name=x['name'],sha256=x['sha256'],top_keys=x['top_keys'][:8],configuration=x['configuration'])
                for x in row['records'][:4]],runtime_commands=calls[:1]))
    exported['artifact_inventory']=summary
    print(json.dumps(dict(p0=exported,archive_sha256=sha(record),artifact_inventory_sha256=sha(p/'P0_artifacts.json')),ensure_ascii=True),flush=True)
