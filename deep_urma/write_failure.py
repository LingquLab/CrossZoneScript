#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""只读提取 WRITE launcher 原始错误和阶段标记，保留有限长度并过滤认证字段。"""
import json
import logging
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery, remote
from build_via_bridge import HOST, REVISION


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    root=Path.cwd()/'deep-urma-functional'/REVISION
    saved={}
    for name in ('container-build-result.json','write-k1-result.json'):
        p=root/name
        saved[name]=json.loads(p.read_text(encoding='utf-8')) if p.is_file() else {'found':False}
    code=r'''import json,re
from pathlib import Path
p=Path(HOST)/'write-k1-launch.log'
build_summary=Path(HOST)/'build-summary.json'
if not p.is_file() and build_summary.is_file():
    build=json.loads(build_summary.read_text())
    stage=build.get('stage')
    names={'source_fetch':['clone','fetch','checkout'],'submodules':['submodules'],
           'wheel_build':['wheel'],'isolated_install':['install'],'import_api':['import']}.get(stage,[])
    candidates=[Path(HOST)/'logs'/(name+'.log') for name in names]
    existing=[path for path in candidates if path.is_file()]
    if existing:p=existing[-1]
report={'log_found':p.is_file()}
report['log_name']=p.name
if p.is_file():
    size=p.stat().st_size
    with p.open('rb') as f:
        head=f.read(131072)
        if size>131072:
            f.seek(max(131072,size-131072));tail=f.read(131072)
        else:tail=b''
    text=(head+b'\n'+tail).decode('utf-8',errors='replace')
    report.update(log_bytes=size,truncated=size>262144,
        hccl_links_seen='HCCL_LINKS' in text,case_summary_seen='CASE ep' in text,
        functional_pass_seen='FUNCTIONAL_PASS' in text)
    selected=[];seen=set()
    for line in text.splitlines():
        clean=re.sub(r'^\[rank\d+\]:\s*','',line).strip()
        if not re.search(r'error:|fatal error|RuntimeError:|ImportError:|ModuleNotFoundError:|AssertionError:|ValueError:|TypeError:|undefined symbol|No such file|failed:|payload mismatch|CQ timeout|drain timeout|No UBC_CTP|ChildFailedError|Error Code|ERR\d+',clean,re.I):continue
        if re.search(r'password|passwd|authorization|bearer|secret|credential|api[_-]?key',clean,re.I):continue
        clean=''.join(c for c in clean if c.isprintable())[:650]
        if clean not in seen:
            seen.add(clean);selected.append(clean)
    report['error_excerpt']=selected[:16]
    notes=[]
    for line in text.splitlines():
        clean=re.sub(r'^\[rank\d+\]:\s*','',line).strip()
        if 'note:' not in clean:continue
        if re.search(r'password|passwd|authorization|bearer|secret|credential|api[_-]?key',clean,re.I):continue
        clean=''.join(c for c in clean if c.isprintable())[:650]
        if clean not in notes:notes.append(clean)
    report['compiler_notes']=notes[:24]
    frames=[]
    for line in text.splitlines():
        clean=re.sub(r'^\[rank\d+\]:\s*','',line).strip()
        if clean.startswith('File "') and clean not in frames:frames.append(clean[:350])
    report['traceback_frames']=frames[-10:]
print(json.dumps(report))
'''.replace('HOST',repr(HOST))
    rows=[]
    for node in (0,1):
        row={'node':node}
        try:
            with connect_recovery(node,[]) as client:row.update(remote(client,code,25))
        except Exception as exc:row['collection_error']=type(exc).__name__
        rows.append(row)
    (root/'write-k1-failure-evidence.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps({'revision':REVISION,'saved_reports':saved,'nodes':rows}),flush=True)
    return 0 if all('collection_error' not in row for row in rows) else 2


if __name__=='__main__':raise SystemExit(main())
