"""Real file/archive fixtures: 192 profiles, calibrated merge and hash rejection."""
import ast
import contextlib
import copy
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
from unittest.mock import patch

import collect_profiles as collect
import config


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cases = [dict(bs=bs, run_id='fixture-bs'+str(bs), total_native_events=64, observed_fast_packets_final_round=64) for bs in [256,512,1024]]
        for case in cases:
            folder = root / 'runtime/results' / case['run_id']
            folder.mkdir(parents=True)
            for rank in range(64):
                trace = dict(traceEvents=[dict(name='KERNEL_TIMING', pid=rank, tid=0, ph='X', ts=0, dur=1)],
                    metadata=dict(clock='rank0-calibrated',timer_protocol=11,clock_alignment=dict(reference_cycle=10000+case['bs']),kernel_span_us=1))
                path = folder / f'rank{rank:04d}_profile.zip'
                with zipfile.ZipFile(path,'w') as archive:
                    archive.writestr(f'rank{rank:04d}_timer.json',json.dumps(trace))
                    archive.writestr(f'rank{rank:04d}_timer.csv','core,lane,family\n0,AIC,KERNEL_TIMING\n')
                row = dict(rank=rank,bs=case['bs'],pass_=True,stage='complete',commit=config.COMMITS['faststart'],mode='profile',
                    megamoe_kernel_completed=True,trace_events=1,trace_zip=str(path),trace_zip_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    profile=dict(timer_protocol=11,kernel_span_us=1),clock_samples=[dict(reference_cycle=10000+case['bs'])])
                (folder/f'rank{rank:04d}.json').write_text(json.dumps(row))
        components=[]
        with patch.object(config,'ROOT',str(root)):
            for node in range(8):
                code=collect.inspect_source(node,cases);ast.parse(code)
                with contextlib.redirect_stdout(io.StringIO()) as capture:exec(code,{})
                metadata=json.loads(capture.getvalue());assert metadata['files']==48
                code=collect.stream_source(node,cases);ast.parse(code)
                path=root/f'node{node}.tar.gz'
                with path.open('wb') as output:
                    result=subprocess.run([sys.executable,'-B','-c',code],stdout=output,stderr=subprocess.PIPE,timeout=10)
                assert result.returncode==0,result.stderr
                collect.verify_component(path,metadata)
                tampered=copy.deepcopy(metadata);tampered['items'][0]['sha256']='0'*64
                try:collect.verify_component(path,tampered)
                except AssertionError:pass
                else:raise AssertionError('Incorrect source hash accepted')
                components.append(path)
        destination=root/'bundle.zip'
        with zipfile.ZipFile(destination,'w') as archive:
            merged=[collect.merge_case(case,components,root,archive) for case in cases]
        assert all(item['ranks']==64 and item['native_events']==64 for item in merged)
        with zipfile.ZipFile(destination) as archive:
            assert archive.testzip() is None and len(archive.namelist())==387
        for item in merged:
            with gzip.open(item['merged_trace'],'rt') as handle:trace=json.load(handle)
            assert len(trace['traceEvents'])==64 and trace['metadata']['world']==64
    print('PASS: 192 rank ZIP/CSV/JSON profiles; source hashes checked; same-clock merged traces contain all 64 ranks')


if __name__=='__main__':
    main()
