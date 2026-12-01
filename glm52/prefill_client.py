# Copyright (c) 2026 TileXR Project.
# Synthetic token-ID requests; report HTTP-to-first-token timing, never kernel-only timing.
import hashlib
import json
import math
from pathlib import Path
import statistics
import time
import urllib.request

def one_request(url, *, input_tokens=8192):
    payload={'model':'glm-5.2','prompt':[1000+i%1000 for i in range(input_tokens)],
             'max_tokens':1,'temperature':0,'ignore_eos':True,'skip_special_tokens':False,
             'stream':True,'stream_options':{'include_usage':True}}
    request=urllib.request.Request(url,data=json.dumps(payload).encode(),
                                   headers={'Content-Type':'application/json'})
    usage=None
    first=None
    pieces=[]
    done=False
    started=time.perf_counter()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request,timeout=180) as response:
        assert response.status==200
        for raw in response:
            line=raw.decode('utf-8').strip()
            if not line or not line.startswith('data:'):continue
            data=line[5:].strip()
            if data=='[DONE]':done=True;break
            item=json.loads(data)
            assert 'error' not in item, 'server returned an SSE error'
            if item.get('usage') is not None:usage=item['usage']
            choices=item.get('choices',[])
            for choice in choices:
                text=choice.get('text','')
                assert isinstance(text,str)
                if text:
                    if first is None:first=time.perf_counter()
                    pieces.append(text)
    finished=time.perf_counter()
    assert done and first is not None and usage is not None
    assert usage['prompt_tokens']==input_tokens and usage['completion_tokens']==1
    assert usage['total_tokens']==input_tokens+1
    return {'status':'PASS','prompt_tokens':input_tokens,'completion_tokens':1,
            'ttft_ms':(first-started)*1000,'end_to_end_ms':(finished-started)*1000,
            'output_sha256':hashlib.sha256(''.join(pieces).encode()).hexdigest()}

def run(url,output):
    assert not output.exists(), 'inspect existing request evidence before replay'
    report={'status':'FAIL','input_tokens':8192,'output_tokens':1,'warmup_requests':2,
            'measured_requests':5,'timing_boundary':'HTTP request start to first nonempty generated text chunk',
            'prefix_caching':False,'execution_mode':'eager','requests':[]}
    try:
        for index in range(7):
            item=one_request(url)
            item.update({'index':index,'phase':'warmup' if index<2 else 'measured'})
            report['requests'].append(item)
            output.write_text(json.dumps(report))
        times=[entry['ttft_ms'] for entry in report['requests'] if entry['phase']=='measured']
        report['ttft_ms']={'median':statistics.median(times),'min':min(times),'max':max(times),
                           'p95_nearest_rank':sorted(times)[math.ceil(.95*len(times))-1]}
        report['status']='PASS'
    except Exception as error:
        report['error_class']=type(error).__name__
        report['http_status']=getattr(error,'code',None)
    output.write_text(json.dumps(report))
    return report

if __name__=='__main__':
    result=run('http://127.0.0.1:18082/v1/completions',Path(__file__).with_name('prefill-requests-1.json'))
    print(json.dumps(result))
    raise SystemExit(0 if result['status']=='PASS' else 1)
