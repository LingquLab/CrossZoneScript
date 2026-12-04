"""Compare online quantization with prequantized transfer on the same eight-slot binary."""
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

OLD = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
NEW = '64cb2827b784e49608d194a2d87d48f31c54b832'
BASE = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT = pathlib.Path('/root/tilexr-build-validation/quant-transfer-unified-64cb2827b784-v1')
GATES = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
KERNEL_SHA = '4fdf554dc610d2f8a1b87e95cc15eb04fc38a26cd1d911e8a3685b2e727cdae2'
SMOOTH_SHA = '1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'


def blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def main():
    data = globals().get('DELTA_ARCHIVE_BYTES')
    if data is None:
        data = sys.stdin.buffer.read()
    assert hashlib.sha256(data).hexdigest() == DELTA_SHA256
    ROOT.mkdir(exist_ok=False)
    receipt = ROOT / 'result.json'
    state = {'sha': NEW, 'previous_sha': OLD, 'host': '90.90.93.81', 'cann_version': '9.3.0',
             'devices': [8, 12], 'local_diagnostic': False, 'topology_groups': [[8,9,10],[12,13,14,15]],
             'status': 'PREPARING', 'experiment_launched': False, 'hccl_repeated': False,
             'device_reset': False, 'root': str(ROOT)}

    def save():
        receipt.write_text(json.dumps(state, indent=2))

    source = BASE / 'source'
    binary = source / 'build-quant-ablation/src/ep/tilexr_quant_mte_ablation'
    kernel = binary.with_name('tilexr_ep_quant_mte_ablation.o')
    native = ('set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\n'
              'unset ASCEND_RT_VISIBLE_DEVICES\n')
    try:
        prior_root=pathlib.Path('/root/tilexr-build-validation/syncfix-mte-only-7ae35dddecbe-v1')
        prior=json.loads((prior_root/'result.json').read_text())
        assert prior['sha']=='7ae35dddecbe16f21e26cb3d9691e086bb853fe8' and prior['status']=='PASS' and len(prior['cases'])==16
        cached=pathlib.Path(prior['build_dir']);assert cached==source/'build-quant-transfer-040'
        for item in prior['artifacts']['ablation']:assert hashlib.sha256(pathlib.Path(item['path']).read_bytes()).hexdigest()==item['sha256'],'7ae cache artifact mismatch'
        oldmanifest=json.loads((prior_root/'source-delta-manifest.json').read_text())
        for item in oldmanifest['files']:assert blob((source/item['path']).read_bytes())==item['new_blob'],'7ae source no longer matches: '+item['path']
        reference=ROOT/'reference-7ae';reference.mkdir()
        for name in ['result.json','summary.json','cases.csv','comparison.csv','source-delta-manifest.json']:shutil.copy2(prior_root/name,reference/name)
        backups=ROOT/'prior-compiled-7ae';backups.mkdir()
        for item in prior['artifacts']['ablation']:shutil.copy2(item['path'],backups/pathlib.Path(item['path']).name)
        state['cached_build_reused']=str(cached);state['previous_artifacts']=prior['artifacts']['ablation']
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            manifest = json.load(archive.extractfile('manifest.json'))
            assert manifest['sha'] == NEW
            assert not manifest['kernel_unchanged'] and manifest['dependency_pins_unchanged'] and len(manifest['files'])==12
            authoritative = manifest.get('source_base_sha') == 'a482452e0d3374bf935cb5786ac04123d7547e23'
            if authoritative:
                assert prior['sha']=='7ae35dddecbe16f21e26cb3d9691e086bb853fe8'
                mismatches = []
                for item in manifest['base_files']:
                    target = source / item['path']
                    content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
                    if blob(content) != item['blob']:
                        mismatches.append(item['path'])
                assert not mismatches, 'Outside nine-file snapshot mismatch: ' + ','.join(mismatches[:4])
                state.pop('previous_sha', None)
                state['previous_source_sha'] = prior['sha']
                state['ablation_change']='Matched14336B GM input per token; Smooth28672B in bothINT8 paths; Window modes4..7; separate schema2 six-field Trace6176B; ABI40 and slots8/V0 unchanged.'
                state['source_composition'] = {'base_sha': manifest['source_base_sha'], 'override_sha': NEW,
                    'exported_files': [{k: x[k] for k in ['path', 'new_blob', 'sha256']} for x in manifest['files']],
                    'full_change_set_from_base': manifest['full_change_set'], 'base_files_verified': len(manifest['base_files']),
                    'full_git_checkout_claimed': False}
            else:
                assert manifest['old_sha'] == OLD
            for item in manifest['files']:
                relative = pathlib.PurePosixPath(item['path'])
                assert not relative.is_absolute() and '..' not in relative.parts
                target = source / item['path']
                if not authoritative:
                    assert blob(target.read_bytes()) == item['old_blob'], 'Baseline source mismatch: ' + item['path']
                content = archive.extractfile('source/' + item['path']).read()
                assert blob(content) == item['new_blob']
                backup = ROOT / 'previous-source' / item['path']
                backup.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    shutil.copy2(target, backup)
                snapshot = ROOT / 'exact-candidate-files' / item['path']
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                snapshot.write_bytes(content)
                assert hashlib.sha256(content).hexdigest() == item.get('sha256', hashlib.sha256(content).hexdigest())
                if not target.exists() or target.read_bytes() != content:
                    temp = target.with_name(target.name + '.published-candidate.tmp')
                    temp.write_bytes(content)
                    os.replace(temp, target)
            (ROOT / 'source-delta-manifest.json').write_text(json.dumps(manifest, indent=2))
        state.update(abi_bytes={'ablation':40},devices=[8,12],build_dir=str(cached),status='BUILDING')
        def logged(stage,args,timeout,prefix=native):
            state.update(stage=stage,last_command=shlex.join(args));save();logs=ROOT/'logs';logs.mkdir(exist_ok=True);start=time.monotonic()
            with (logs/(stage+'.stdout')).open('wb') as out,(logs/(stage+'.stderr')).open('wb') as err:
                p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=source,stdout=out,stderr=err,timeout=timeout)
            out=(logs/(stage+'.stdout')).read_text(errors='replace');err=(logs/(stage+'.stderr')).read_text(errors='replace');state[stage+'_exit']=p.returncode;state[stage+'_wall_seconds']=time.monotonic()-start
            if p.returncode:state['first_errors']=[x[:500] for x in (err+'\n'+out).splitlines() if re.search(r'error:|failed|undefined reference|CMake Error|invalid',x,re.I)][:12]
            save();return p.returncode,out,err
        prefix=native+'export TILEXR_CANN_HOME='+shlex.quote(str(BASE/'cann-view'))+'\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n'
        rc,out,err=logged('configure',['cmake','-S',str(source),'-B',str(cached),'-DTILEXR_BUILD_EP=ON','-DTILEXR_BUILD_QUANT_MTE_ABLATION=ON','-DTILEXR_ABLATION_SEND_SLOTS=8','-DTILEXR_ABLATION_INT8_VECTOR_SCALE=OFF'],180,prefix);assert rc==0,'CANN configure failed'
        state['artifacts']={};state['assembly']={}
        for name,target,stem in [('ablation','tilexr_quant_mte_ablation','tilexr_ep_quant_mte_ablation')]:
            rc,out,err=logged('build-'+name,['cmake','--build',str(cached),'--target',target,'-j8'],720,prefix);assert rc==0,'CANN build failed '+name
            binary=cached/'src/ep'/target;kernel=cached/'src/ep'/(stem+'.o');lib=cached/'src/comm/libtile-comm.so'
            state['artifacts'][name]=[{'path':str(f),'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in [binary,kernel,lib]]
            rc,out,err=logged('ldd-'+name,['ldd',str(binary)],25);match=re.search(r'libtile-comm\.so\s+=>\s+(\S+)',out);assert rc==0 and match and pathlib.Path(match[1]).resolve()==lib.resolve()
            tool='/usr/local/Ascend/cann-9.3.0/x86_64-linux/ccec_compiler/bin/llvm-objdump'
            rc,out,err=logged('objdump-'+name,[tool,'-d',str(kernel)],90);assert rc==0,'Objdump failure '+name
            (ROOT/(name+'.disassembly.txt')).write_text(out);events=[];backs=[];functions=[];selected=set();items=[];current=''
            for line in out.splitlines():
                m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
                if m:current=m[2];functions.append({'pc':m[1],'symbol':current});continue
                m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
                if not m:continue
                pc=int(m[1],16);ins=m[2].strip();items.append((pc,ins,current))
                if re.search(r'SET_FLAG|WAIT_FLAG|\bBAR\.|SMEM_BAR|SYS_CNT',ins):events.append({'pc':hex(pc),'instruction':ins,'symbol':current})
                targetpc=re.search(r'<[^>]*\+0x([0-9a-f]+)>',ins)
                if targetpc and 'JUMP' in ins and int(targetpc[1],16)<pc:backs.append({'pc':hex(pc),'instruction':ins,'symbol':current})
            if name=='mte_only':
                for i,(pc,ins,sym) in enumerate(items):
                    if re.search(r'SET_FLAG|WAIT_FLAG|SYS_CNT|MOV_UB_TO_OUT|MOV_OUT_TO_UB|JUMP|CMP\.',ins):selected.update(range(max(0,i-2),min(len(items),i+3)))
            result={'disassembly_sha256':hashlib.sha256(out.encode()).hexdigest(),'events':events,'backedges':backs,'functions':functions[:6]}
            if selected:result['instruction_focus']=[hex(items[i][0])+': '+items[i][1] for i in sorted(selected)][:140]
            state['assembly'][name]=result;(ROOT/(name+'.assembly-inventory.json')).write_text(json.dumps(result,indent=2));save()
        cache=(cached/'CMakeCache.txt').read_text();assert 'TILEXR_ABLATION_SEND_SLOTS:STRING=8' in cache and 'TILEXR_ABLATION_INT8_VECTOR_SCALE:BOOL=OFF' in cache
        ff=[f for f in cached.rglob('flags.make') if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f)]
        assert ff and all('TILEXR_ABLATION_SEND_SLOTS=8' in f.read_text() and 'TILEXR_ABLATION_INT8_VECTOR_SCALE=0' in f.read_text() for f in ff)
        state.update(status='BUILT_NEEDS_ASSEMBLY_REVIEW',host_kernel_definitions_verified=True);save()
    except Exception as exc:
        state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:500]);save()
    brief={k:v for k,v in state.items() if k not in ['source_composition','previous_artifacts','assembly']}
    if 'assembly' in state:
        a=state['assembly'].get('ablation',{});text=(ROOT/'ablation.disassembly.txt').read_text();items=[];current=''
        for line in text.splitlines():
            m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
            if m:current=m[2];continue
            m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
            if m:items.append((int(m[1],16),m[2].strip(),current))
        loads=[];counters=[]
        for i,(pc,ins,sym) in enumerate(items):
            if 'MOV_OUT_TO_UB' in ins and sym=='tilexr_ep_quant_mte_ablation$local':loads.append({'pc':hex(pc),'context':[hex(q)+': '+x for q,x,z in items[max(0,i-9):i+4]]})
            if 'SYS_CNT' in ins and sym=='tilexr_ep_quant_mte_ablation$local':counters.append({'pc':hex(pc),'context':[hex(q)+': '+x for q,x,z in items[max(0,i-5):i+4]]})
        evidence={'functions':a.get('functions',[]),'disassembly_sha256':a.get('disassembly_sha256'),'mte2_loads':loads[:12],'counter_boundaries':counters[:12],'entry':[hex(q)+': '+x for q,x,z in items[:75]]}
        (ROOT/'build-static-focus.json').write_text(json.dumps(evidence,indent=2));brief['static_focus']=evidence
    print(json.dumps(brief))
if __name__=='__main__':main()
