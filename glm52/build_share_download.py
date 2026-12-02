# Copyright (c) 2026 TileXR Project.
# Produce a single public script with fixed nonoverlapping assignments and pinned hashes.
import argparse
import hashlib
import json
from pathlib import Path
import re

def split_three(numbers):
    numbers=sorted(numbers)
    if len(set(numbers))!=len(numbers):raise ValueError('duplicate shard number')
    base,remainder=divmod(len(numbers),3)
    result={}
    offset=0
    for part in range(1,4):
        count=base+(part<=remainder)
        result[str(part)]=numbers[offset:offset+count]
        offset+=count
    return result

def make_plan(manifest,completed,*,snapshot_unix):
    shards={}
    for entry in manifest['Data']['Files']:
        match=re.fullmatch(r'quant_model_weights-(\d{5})-of-00099\.safetensors',entry['Path'])
        if not match:continue
        assert entry['Type']=='blob' and entry['Size']>0
        assert entry['Revision']=='4f470ee4c91fc9ea2318501a051e6015995e295d'
        assert re.fullmatch('[0-9a-fA-F]{64}',entry['Sha256'])
        n=int(match.group(1))
        assert str(n) not in shards
        shards[str(n)]={key:entry[key] for key in ['Path','Revision','Size','Sha256']}
        shards[str(n)]['Sha256']=entry['Sha256'].lower()
    assert set(shards)=={str(n) for n in range(1,100)}
    completed=set(completed)
    assert completed<=set(range(1,100))
    remaining=sorted(set(range(1,100))-completed)
    plan={'version':1,'model':'Eco-Tech/GLM-5.2-w4a4c8-mxfp4','snapshot_unix':snapshot_unix,
          'completed_main_shards':sorted(completed),'remaining_main_shards':remaining,
          'groups':split_three(remaining),'shards':shards}
    plan['plan_id']=hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return plan

def render(plan):
    root=Path(__file__).parent
    ranges=(root/'range_download.py').read_text()
    routes=(root/'download_routes.py').read_text().replace('from range_download import RangeError, connection_details\n','')
    cli=(root/'share_downloader.py').read_text()
    cli=cli.replace('from range_download import RangeError,atomic_json,resume_with_retries,sha_file\n','').replace('from download_routes import DownloadRoutes\n','')
    cli=cli.replace('PLAN = None  # Filled by build_share_download.py.','PLAN = json.loads('+repr(json.dumps(plan,sort_keys=True,separators=(',',':')))+')')
    source='#!/usr/bin/env python3\n# GLM-5.2 three-person download; Python standard library only.\n'+ranges+'\n'+routes+'\n'+cli
    compile(source,'download_glm52_parts.py','exec')
    return source

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--manifest',required=True,type=Path)
    parser.add_argument('--snapshot',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    snapshot=json.loads(args.snapshot.read_text())
    plan=make_plan(json.loads(args.manifest.read_text()),snapshot['completed_main_shards'],snapshot_unix=snapshot['observed_unix'])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(render(plan))
    args.output.with_suffix('.plan.json').write_text(json.dumps(plan,indent=2))
    print(json.dumps({'plan_id':plan['plan_id'],'groups':plan['groups'],
                     'group_bytes':{part:sum(plan['shards'][str(n)]['Size'] for n in numbers) for part,numbers in plan['groups'].items()}}))
