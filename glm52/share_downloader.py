# Copyright (c) 2026 TileXR Project.
# The builder combines this CLI and its standard-library-only helpers into one shareable file.
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from range_download import RangeError,atomic_json,resume_with_retries,sha_file
from download_routes import DownloadRoutes

PLAN = None  # Filled by build_share_download.py.

def publish_file(partial,target,expected_sha):
    if target.exists():
        if target.is_symlink() or sha_file(target)!=expected_sha:
            raise RuntimeError('existing target differs from pinned manifest; not overwritten')
        partial.unlink()
        return
    try:
        if os.name=='nt':os.rename(partial,target)
        else:
            os.link(partial,target)
            partial.unlink()
    except FileExistsError:
        if target.is_symlink() or sha_file(target)!=expected_sha:raise
        partial.unlink()

def build_routes(proxy,insecure):
    if proxy=='direct':proxies={}
    elif proxy:
        parsed=urllib.parse.urlparse(proxy)
        if parsed.scheme not in ('http','https') or not parsed.hostname:
            raise ValueError('--proxy must be an http(s) URL or direct')
        proxies={'http':proxy,'https':proxy}
    else:proxies={k:v for k,v in urllib.request.getproxies().items() if k in ('http','https')}
    def factory(mapping):
        def create():
            context=ssl._create_unverified_context() if insecure else ssl.create_default_context()
            return urllib.request.build_opener(urllib.request.ProxyHandler(mapping),
                                               urllib.request.HTTPSHandler(context=context))
        return create
    routes=DownloadRoutes(factories={'configured_proxy':factory(proxies),'direct':factory({})})
    routes.proxy_metadata={scheme:{'host':urllib.parse.urlparse(value).hostname,
                                  'port':urllib.parse.urlparse(value).port}
                           for scheme,value in proxies.items()}
    return routes

def main(argv=None):
    parser=argparse.ArgumentParser(description='GLM-5.2: download one fixed group with resumable ranges and SHA256 verification.')
    parser.add_argument('--part',required=True,type=int,choices=(1,2,3))
    parser.add_argument('--output',type=Path,help='destination directory; default: GLM-5.2-partN')
    parser.add_argument('--list',action='store_true',help='show this group without downloading')
    parser.add_argument('--workers',type=int,default=4,choices=range(1,17),metavar='1..16')
    parser.add_argument('--proxy',help='use this process-local proxy URL, or direct; default: existing proxy then direct fallback')
    parser.add_argument('--insecure',action='store_true',help='skip TLS certificate verification for these downloads only')
    parser.add_argument('--max-hours',type=float,default=48)
    args=parser.parse_args(argv)
    if not PLAN:parser.error('use the generated download_glm52_parts.py file')
    if not 0<args.max_hours<=168:parser.error('--max-hours must be between 0 and 168')
    identity={k:v for k,v in PLAN.items() if k!='plan_id'}
    expected_plan=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if PLAN['plan_id']!=expected_plan:parser.error('embedded assignment plan checksum mismatch')
    numbers=PLAN['groups'][str(args.part)]
    entries=[PLAN['shards'][str(n)] for n in numbers]
    total=sum(entry['Size'] for entry in entries)
    print('Plan '+PLAN['plan_id'][:16]+' | part '+str(args.part)+'/3 | '+str(len(entries))+' files | '+f'{total/2**30:.2f} GiB',flush=True)
    print('Shards: '+', '.join(str(n) for n in numbers),flush=True)
    if args.list:return 0
    output=(args.output or Path('GLM-5.2-part'+str(args.part))).resolve()
    output.mkdir(parents=True,exist_ok=True)
    routes=build_routes(args.proxy,args.insecure)
    stop=threading.Event()
    deadline=time.monotonic()+args.max_hours*3600
    progress_file=output/('download-part'+str(args.part)+'.progress.json')
    report={'plan_id':PLAN['plan_id'],'part':args.part,'status':'RUNNING','expected_files':len(entries),
            'expected_bytes':total,'verified_files':0,'verified_bytes':0,'files':[],
            'source':'Eco-Tech/GLM-5.2-w4a4c8-mxfp4','network_retries':0}
    lock=threading.Lock()
    last_print=[0.0]
    def save():
        report['updated_unix']=time.time()
        report['routes']=routes.snapshot()
        report['routes']['tls_verification']=not args.insecure
        atomic_json(progress_file,report)
    def interrupt(signum,frame):
        stop.set()
        raise KeyboardInterrupt
    original_signal=signal.signal(signal.SIGINT,interrupt)
    try:
        save()
        pending=[]
        for entry in entries:
            target=output/entry['Path']
            if target.exists():
                if target.is_symlink() or not target.is_file() or target.stat().st_size!=entry['Size'] or sha_file(target)!=entry['Sha256']:
                    raise RuntimeError('existing target differs from manifest: '+entry['Path'])
                report['verified_files']+=1
                report['verified_bytes']+=entry['Size']
                report['files'].append({'name':entry['Path'],'bytes':entry['Size'],'sha256':entry['Sha256'],'reused':True})
            else:pending.append(entry)
        reserve=2**30
        required=sum(entry['Size'] for entry in pending)
        # Do not infer allocated bytes from sparse-file length. Credit only complete recorded chunks.
        for entry in pending:
            partial=output/(entry['Path']+'.part'+str(args.part)+'.partial')
            record=output/(entry['Path']+'.part'+str(args.part)+'.chunks.json')
            if partial.exists() and record.exists():
                retained=json.loads(record.read_text())
                if retained['identity']['sha256']!=entry['Sha256']:raise RuntimeError('resume record belongs to different content')
                required-=sum(min(retained['identity']['chunk_bytes'],entry['Size']-int(n)*retained['identity']['chunk_bytes']) for n in retained['chunks'])
        if shutil.disk_usage(output).free<max(0,required)+reserve:
            raise RuntimeError('insufficient output disk space; need about '+f'{max(0,required)/2**30:.2f}'+' GiB plus 1 GiB reserve')
        for index,entry in enumerate(pending,1):
            target=output/entry['Path']
            partial=output/(entry['Path']+'.part'+str(args.part)+'.partial')
            record=output/(entry['Path']+'.part'+str(args.part)+'.chunks.json')
            def progress(value):
                with lock:
                    report['active']={'name':entry['Path'],'phase':'DOWNLOAD',**value}
                    now=time.monotonic()
                    if now-last_print[0]>=5:
                        save()
                        print(f'[{args.part}/3] {entry["Path"]} {value["bytes"]/2**20:.0f}/{entry["Size"]/2**20:.0f} MiB | completed {report["verified_files"]}/{len(entries)} | route {routes.snapshot()["selected"]}',flush=True)
                        last_print[0]=now
            def retry(value):
                with lock:
                    report['network_retries']+=1
                    report['active']={'name':entry['Path'],'phase':'RETRY',**value}
                    save()
                    print('Network retry: '+value['category']+'; wait '+str(round(value['backoff_seconds']))+'s',flush=True)
            url='https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/'+entry['Revision']+'/'+entry['Path']
            verified=resume_with_retries(url,entry,partial,record,stop,deadline,progress,retry,
                                         workers=args.workers,request_timeout=60,open_url=routes.open)
            publish_file(partial,target,entry['Sha256'])
            if record.exists():record.unlink()
            report['verified_files']+=1
            report['verified_bytes']+=entry['Size']
            report['files'].append({'name':entry['Path'],**verified})
            report.pop('active',None)
            save()
            print('Verified: '+entry['Path'],flush=True)
        report['status']='PASS'
        save()
        print('DONE: '+str(report['verified_files'])+' verified files in '+str(output),flush=True)
        return 0
    except KeyboardInterrupt:
        report['status']='PAUSED'
        save()
        print('Paused. Re-run the same command to resume; partial files were retained.',flush=True)
        return 130
    except Exception as error:
        report.update({'status':'PARTIAL','error_class':type(error).__name__})
        if isinstance(error,RangeError):report['error_category']=error.category
        save()
        # Avoid printing network URLs or proxy credentials in exception strings.
        message=str(error) if isinstance(error,RuntimeError) else type(error).__name__
        print('Stopped: '+message+'. Check '+str(progress_file),file=sys.stderr,flush=True)
        return 1
    finally:signal.signal(signal.SIGINT,original_signal)

if __name__=='__main__':raise SystemExit(main())
