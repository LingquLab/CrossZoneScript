#!/usr/bin/env python3
# GLM-5.2 three-person download; Python standard library only.
# Copyright (c) 2026 TileXR Project.
# Resume immutable files with bounded HTTP ranges, durable chunk records and a mandatory full-file hash.
import hashlib
import json
import math
import os
from pathlib import Path
import re
import ssl
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

class RangeError(Exception):
    def __init__(self, category, *, http_status=None, details=None):
        super().__init__(category)
        self.category = category
        self.http_status = http_status
        self.details = details or {}

def connection_details(error):
    reason = getattr(error,'reason',error)
    tunnel = re.search(r'tunnel connection failed:\s*(\d{3})',str(reason),re.I)
    return {'reason_class':type(reason).__name__, 'errno':getattr(reason,'errno',None),
            'tunnel_status':int(tunnel[1]) if tunnel else None}

def retryable(error):
    if not isinstance(error,RangeError) or error.details.get('tunnel_status') in (401,403,407):
        return False
    if error.http_status is not None:
        return error.http_status in (408,429,500,502,503,504)
    return error.category in ('URLError','TimeoutError','IncompleteRead','ConnectionResetError',
                              'ConnectionAbortedError','RemoteDisconnected','SSLEOFError',
                              'truncated_or_excess_range','all_download_routes_unavailable')

def resume_with_retries(url,entry,path,record,stop,deadline,progress=lambda value:None,
                        retry_progress=lambda value:None,*,backoff_seconds=15,**options):
    attempt=0
    while True:
        attempt+=1
        try:
            return resume_file(url,entry,path,record,stop,deadline,progress,**options)
        except RangeError as error:
            if not retryable(error) or stop.is_set() or time.monotonic()>=deadline:
                raise
            delay=min(60,backoff_seconds*2**min(attempt-1,3),max(0,deadline-time.monotonic()))
            retry_progress({'retry_count':attempt,'category':error.category,
                            'http_status':error.http_status,'connection':error.details,
                            'backoff_seconds':delay,'next_retry_unix':time.time()+delay})
            if stop.wait(delay) or time.monotonic()>=deadline:
                raise RangeError('stopped_at_checkpoint') from None

def atomic_json(path, value):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value))
    for attempt in range(20):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(.05)

def sha_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608), b''):
            digest.update(block)
    return digest.hexdigest()

def resume_file(url, entry, path, record, stop, deadline, progress=lambda value:None,
                *, workers=8, chunk_bytes=16777216, request_timeout=45, open_url=None):
    size = entry['Size']
    expected = entry['Sha256'].lower()
    total = math.ceil(size / chunk_bytes)
    identity = {'name':entry['Path'], 'revision':entry['Revision'], 'size':size,
                'sha256':expected, 'chunk_bytes':chunk_bytes}
    if record.is_file():
        state = json.loads(record.read_text())
        assert state['identity'] == identity and path.is_file()
    else:
        state = {'identity':identity, 'chunks':{}, 'adopted_prefix_bytes':0}
        if path.is_file():
            prefix_size = path.stat().st_size
            assert prefix_size <= size
            prefix = hashlib.sha256()
            with path.open('rb') as source:
                index = 0
                while True:
                    data = source.read(chunk_bytes)
                    if not data:
                        break
                    prefix.update(data)
                    wanted = min(chunk_bytes, size - index * chunk_bytes)
                    if len(data) == wanted:
                        state['chunks'][str(index)] = hashlib.sha256(data).hexdigest()
                    index += 1
            state['adopted_prefix_bytes'] = prefix_size
            state['adopted_prefix_sha256'] = prefix.hexdigest()
        else:
            path.touch(exist_ok=False)
    # A completion flag alone is insufficient after interruption: validate retained bytes.
    for key, digest in list(state['chunks'].items()):
        index = int(key)
        assert 0 <= index < total
        wanted = min(chunk_bytes, size - index * chunk_bytes)
        with path.open('rb') as source:
            source.seek(index * chunk_bytes)
            data = source.read(wanted)
        if len(data) != wanted or hashlib.sha256(data).hexdigest() != digest:
            del state['chunks'][key]
    atomic_json(record, state)
    lock = threading.Lock()
    aborted = threading.Event()
    failures = []
    def notify():
        with lock:
            completed = sum(min(chunk_bytes, size - int(key)*chunk_bytes) for key in state['chunks'])
            value = {'bytes':completed,'completed_chunks':len(state['chunks']),
                     'total_chunks':total,'adopted_prefix_bytes':state['adopted_prefix_bytes']}
        progress(value)
    notify()
    def fetch(index):
        start = index * chunk_bytes
        end = min(size, start + chunk_bytes) - 1
        wanted = end - start + 1
        last = None
        for attempt in range(3):
            if stop.is_set() or aborted.is_set() or time.monotonic() >= deadline:
                raise RangeError('stopped_at_checkpoint')
            try:
                request = urllib.request.Request(url, headers={'Range':f'bytes={start}-{end}',
                                                               'Accept-Encoding':'identity'})
                response = (open_url(request,timeout=request_timeout) if open_url else
                            urllib.request.urlopen(request,context=ssl._create_unverified_context(),
                                                   timeout=request_timeout))
                with response:
                    content_range = response.headers.get('Content-Range')
                    if response.status != 206 or content_range != f'bytes {start}-{end}/{size}':
                        if not (start == 0 and wanted == size and response.status == 200):
                            raise RangeError('content_range_mismatch', http_status=response.status)
                    data = response.read(wanted + 1)
                if len(data) != wanted:
                    raise RangeError('truncated_or_excess_range')
                digest = hashlib.sha256(data).hexdigest()
                with lock:
                    with path.open('r+b') as output:
                        output.seek(start)
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                    state['chunks'][str(index)] = digest
                    atomic_json(record, state)
                notify()
                return
            except Exception as error:
                last = error
                if attempt < 2 and time.monotonic() + (attempt + 1) < deadline:
                    time.sleep(attempt + 1)
        aborted.set()
        error = last if isinstance(last,RangeError) else RangeError(
            type(last).__name__,http_status=getattr(last,'code',None),details=connection_details(last))
        with lock:failures.append(error)
        raise error from None
    missing = [index for index in range(total) if str(index) not in state['chunks']]
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(fetch, missing))
    except RangeError:
        # An earlier-index sibling may observe the abort before map reaches the failed request.
        if failures:raise failures[0] from None
        raise
    assert len(state['chunks']) == total
    if path.stat().st_size != size or sha_file(path) != expected:
        raise RangeError('full_manifest_hash_mismatch')
    return {'verified':True, 'bytes':size, 'sha256':expected,
            'adopted_prefix_bytes':state['adopted_prefix_bytes'], 'chunks':total}

# Copyright (c) 2026 TileXR Project.
# Explicit existing proxy and direct routes; never retain urllib's stale global proxy opener.
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

class DownloadRoutes:
    def __init__(self, *, factories=None):
        self.lock=threading.Lock()
        self.selected='configured_proxy'
        self.switches=0
        self.failures={}
        self.successes={}
        self.proxy_metadata={}
        if factories is None:
            proxies={key:value for key,value in urllib.request.getproxies().items() if key in ('http','https')}
            for key,value in proxies.items():
                parsed=urllib.parse.urlparse(value)
                self.proxy_metadata[key]={'scheme':parsed.scheme,'host':parsed.hostname,
                                          'port':parsed.port,'userinfo_present':parsed.username is not None}
            def factory(mapping):
                return lambda:urllib.request.build_opener(urllib.request.ProxyHandler(mapping),
                    urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
            factories={'configured_proxy':factory(proxies),'direct':factory({})}
        self.factories=factories
        assert set(factories)=={'configured_proxy','direct'}

    def snapshot(self):
        with self.lock:
            return {'selected':self.selected,'switches':self.switches,
                    'failures':dict(self.failures),'successes':dict(self.successes),
                    'proxy_metadata':self.proxy_metadata,'tls_verification':False,
                    'proxy_scope':'download requests only'}

    def open(self,request,*,timeout):
        with self.lock:first=self.selected
        order=[first]+[name for name in self.factories if name!=first]
        errors=[]
        for name in order:
            try:
                # A fresh opener per request observes this process's configured route explicitly.
                response=self.factories[name]().open(request,timeout=timeout)
                with self.lock:
                    self.successes[name]=self.successes.get(name,0)+1
                    if self.selected!=name:self.switches+=1
                    self.selected=name
                return response
            except Exception as error:
                if isinstance(error,urllib.error.HTTPError) and error.code not in (407,408,429,500,502,503,504):
                    raise
                if not isinstance(error,(urllib.error.URLError,TimeoutError,ConnectionError,OSError)):
                    raise
                detail={'route':name,'error_class':type(error).__name__,
                        'http_status':getattr(error,'code',None),**connection_details(error)}
                errors.append(detail)
                with self.lock:self.failures[name]=self.failures.get(name,0)+1
        raise RangeError('all_download_routes_unavailable',details={'routes':errors})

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

PLAN = json.loads('{"completed_main_shards":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43],"groups":{"1":[44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62],"2":[63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,78,79,80,81],"3":[82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99]},"model":"Eco-Tech/GLM-5.2-w4a4c8-mxfp4","plan_id":"fc58ae2e41d156a76ddfdf07ddb5ec0a05ec0a0cd09c2685a1c0101ac2b7238b","remaining_main_shards":[44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,78,79,80,81,82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99],"shards":{"1":{"Path":"quant_model_weights-00001-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"178454ea432453c4a004ba732558ac73390127a1b327e5b4819a367d23eb6ddd","Size":4292614208},"10":{"Path":"quant_model_weights-00010-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"33e51a029058443d5c1b15e4ebaaef360b02b7a75d810c15f872027a0b165b5f","Size":4291817752},"11":{"Path":"quant_model_weights-00011-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"12d9c6fbefb88a4a9cba9a81fd484225e37d3c0a0434d18ad7c00976c6f9acf3","Size":4293652160},"12":{"Path":"quant_model_weights-00012-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"e706e6348d09261a024d33654442152918ada95cf527226e124ad1c490d64ce6","Size":4292992456},"13":{"Path":"quant_model_weights-00013-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d8f28e6a81394560d61d37dbc27fa244fa9a9d39bdc4cada09f2ffce51e9ba43","Size":4289501632},"14":{"Path":"quant_model_weights-00014-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"0721547497b5a922aef4620678777785f005ef6c922003c2233896d749a08738","Size":4289898472},"15":{"Path":"quant_model_weights-00015-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"276e9c3f4a5cbe317e15315f6aab5d53fceea2e28e42a327b435427bf603e043","Size":4289664000},"16":{"Path":"quant_model_weights-00016-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4df59053e63481fd03bf1e60e86bef5761878751f944277ccc6ec1acaf44c09e","Size":4292496136},"17":{"Path":"quant_model_weights-00017-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"04440654c8384823339c2136b26feda24dac2dd6d612cb0babb34c570974672f","Size":4292465184},"18":{"Path":"quant_model_weights-00018-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"c43fa95f442bc3f9e5f8988ce8dc56c5b131424a1fd7c748150f6f6e9d22b33a","Size":4290705648},"19":{"Path":"quant_model_weights-00019-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"0f51935c3512e6305d7621d8345700687c33a9c02a8f585dfdde3ffc3fa34665","Size":4290850968},"2":{"Path":"quant_model_weights-00002-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"be51fe4154e1516e845a8ee6502281a0a4fc18b38537d164291ea7fb11bef318","Size":4294854968},"20":{"Path":"quant_model_weights-00020-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"7f58bb78fd3abe8d868b969d44da433cf80485e2bd20dba8f7cd1f91c0205441","Size":4294597568},"21":{"Path":"quant_model_weights-00021-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1c176497ecb0715c391bc76f548b2d7c367eeb8ffd6fa89a6eab296dd770e47f","Size":4290164744},"22":{"Path":"quant_model_weights-00022-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"39e893220d249c1e106fda935faf098461848fb6ca307edbda4613f719f448ef","Size":4290666936},"23":{"Path":"quant_model_weights-00023-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"5920fb01df865cf47ab0dd3be23487f29aea67dd3977f88713cf93d54c327a1f","Size":4290900880},"24":{"Path":"quant_model_weights-00024-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d0facb02252aef50949aabc86578e28252b9da6161c6380b43cee45c5d6998a6","Size":4293652160},"25":{"Path":"quant_model_weights-00025-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"2a6c4e4961deac3f8c70d80a89199211886bd489238ce887c96fdf2843ae2218","Size":4219116896},"26":{"Path":"quant_model_weights-00026-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4c31ce0676742b00edf0bba73a7b5e940b0b07350c433ac38496b97a211c59b4","Size":4113916704},"27":{"Path":"quant_model_weights-00027-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"55e1eea6314417f349f1a18540339f5b029d6886a34fd27fbdd592e195bef026","Size":3806330976},"28":{"Path":"quant_model_weights-00028-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d3883bf054abff6c48ea0a1e9cd23f2d9a793786520c4c4ccec687c4f1deccd1","Size":4293139120},"29":{"Path":"quant_model_weights-00029-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"6813f16eaddf7878220cc979b8c420916415b39c184379665626d715428d3e9f","Size":4293683272},"3":{"Path":"quant_model_weights-00003-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3463a851eed30ecb987641fe26646142bc40cb967865be5f7c4f4026a57e1c10","Size":4293908152},"30":{"Path":"quant_model_weights-00030-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"99de00f9d0e611468c21859bb552e217e21629506ce3110571af562ca2a825cb","Size":4291720376},"31":{"Path":"quant_model_weights-00031-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1a1db57e880ea2ae8fca01c8512519e2bf3bf2ea023e31c882f6fccc1fa8175b","Size":4294450392},"32":{"Path":"quant_model_weights-00032-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"f14bcc4248c8c2b6816ec2c0c92e49b91e671b23eb72f6b999870e9dba0f7567","Size":4291720688},"33":{"Path":"quant_model_weights-00033-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4e4f844a345b43e7ffdff112418f330f516af6a33a728d3264b4bd94ec13ede2","Size":4290494984},"34":{"Path":"quant_model_weights-00034-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b81fbc64939c1aa24c763fd2471343e773821e890fc2c3b9b4480bc98638998b","Size":4291819784},"35":{"Path":"quant_model_weights-00035-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3acb07780e623bece1eaf1d7a0874755621353e3d9e8616f17c88a2b58ce2a4f","Size":4292477216},"36":{"Path":"quant_model_weights-00036-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1a7c19bf57ebda42627415f18eb1ce4bcb534304649798022174b0556ab741fe","Size":4294177088},"37":{"Path":"quant_model_weights-00037-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"6ef7cda0b21b0801d3f0127e1b9d420942ba26f0d696f53e291d2e7545410e79","Size":4292477200},"38":{"Path":"quant_model_weights-00038-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"a68078b73b08d85bfbe5ecb37c0298cc52beca313eba270c6f742fd0fcbc4e58","Size":4291723008},"39":{"Path":"quant_model_weights-00039-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"885f1da34593b1ee5301f358893b485137b137cb63d77266267641232eb93df7","Size":4294450296},"4":{"Path":"quant_model_weights-00004-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d00e417b56d27e80feca777645b6422cc57bc2b6cfc174ec65b067abe7c69bf4","Size":4291402240},"40":{"Path":"quant_model_weights-00040-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"5bc7417cb96cfa6087dfe3ef16298fcdef7d4c4b7075deb94eee42d2e73cebee","Size":4290560968},"41":{"Path":"quant_model_weights-00041-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"992b773e31fb31448938560fb29bf7c08f460c8604520c2d9b07c9ce5b61fdc9","Size":4289177720},"42":{"Path":"quant_model_weights-00042-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"287edcd91144c64f0f709b7f5d5002b20c518bdddb1a484fe43002fe1a70b1c2","Size":4291155864},"43":{"Path":"quant_model_weights-00043-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4a5f5c47a31b9393251c1fb75a6a686706e38bdb328add0e04fc29fdeec62cec","Size":4294560488},"44":{"Path":"quant_model_weights-00044-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"0f76ce61c5eb3ba4fd5d94d5bbd1599778001d002f3a7493c259d85880b238fd","Size":4292505856},"45":{"Path":"quant_model_weights-00045-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"075020c689c3dfe521d6d76bf3ab64f0a5c1b71f3ce8830d5e2be237e6753367","Size":4289778608},"46":{"Path":"quant_model_weights-00046-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"29e526a9ec224d2be05ad9d5fa287eaf5ab3a5489d8b894f914ac6d4713bdbe1","Size":4294475048},"47":{"Path":"quant_model_weights-00047-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"2eaa847771a72846932a31c8309545788a8a70b8a51743413fb326ea5378b421","Size":4289633096},"48":{"Path":"quant_model_weights-00048-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b6de3d17fa3b29ade62c3ae179c91b87a32fc65e8d389e0429f464744dafa0ec","Size":4291720632},"49":{"Path":"quant_model_weights-00049-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"ec4bf1286de73b02b3e336ab8567a04a0fcbb42f3b448fe8fbb1006ec40a6b4c","Size":4293663384},"5":{"Path":"quant_model_weights-00005-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"2823dd1701655dffca4a4e2e30e024a1682d4ffb7025844ecd55a7d476ed9379","Size":4289479976},"50":{"Path":"quant_model_weights-00050-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1a435081fb593a5009a13710dea032ad4daba6cfc2d1fd7f889f4b5dd5eb800e","Size":4292899432},"51":{"Path":"quant_model_weights-00051-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"82f46c727adb1ed2928e0ab72b348f182b32e72dafbca9f8fec3778d23490604","Size":2707393672},"52":{"Path":"quant_model_weights-00052-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"86a6ad41cf5a97d20a387f41b59e69c5be35b5fb0b2622e1f46689a12907b29f","Size":4294907024},"53":{"Path":"quant_model_weights-00053-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"a7a382ba524f1a39c6c9c566667588dbaa336f7a64eac0b0d1f238d4e32e45a1","Size":4291720128},"54":{"Path":"quant_model_weights-00054-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"5933498f2fae6ef71c6905f3183cd8f56b610c81ebae5c8dce9621a317949639","Size":4291721192},"55":{"Path":"quant_model_weights-00055-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b633c67bfea48795d812b1e34b3eda696fdb2b6eb5a6be11cbaf9ff27f7d85b3","Size":4291721408},"56":{"Path":"quant_model_weights-00056-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"c238aa0df5c42831ff3317c5b78b6cad95ab09307822591f9f45c3bdf2e4733e","Size":4294451040},"57":{"Path":"quant_model_weights-00057-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"cae68925816db5a36fbdfc1fde924daa525b3f898cf0cef4df16c276146e27f2","Size":4291721408},"58":{"Path":"quant_model_weights-00058-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"fd3fc87b66dc9438729302ba7a9b2de6c35315ee0a96a21e305c03440b94825c","Size":4294584440},"59":{"Path":"quant_model_weights-00059-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1839d6b6b191c3b43df94fe7148e4c1d553d210e561e750b7c818429b7885177","Size":4292508608},"6":{"Path":"quant_model_weights-00006-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"7a6f7b49e4e2d1c1d22c0b7df40215c9997a0c42b8b7709f3db1c69c8ca538ce","Size":4294622248},"60":{"Path":"quant_model_weights-00060-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d5da3706becd50597b5e4048de8515676c0e1aaf4cfd877950e3c85f3c814059","Size":4291769080},"61":{"Path":"quant_model_weights-00061-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"e9ff4a2ca3b704752c98346dcf0ea6e4cec9ebbe0c7355e7f2493090190277a9","Size":4290701632},"62":{"Path":"quant_model_weights-00062-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"6242090ca3d95473e47a8498ccac3ad339138301780a96a74fe1916e796ee502","Size":4291721408},"63":{"Path":"quant_model_weights-00063-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"85751212c41631af1315fe746b8374d82672aa45483898a38a4d38c8edd22f77","Size":4292506632},"64":{"Path":"quant_model_weights-00064-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3a4707a17f8bd4fddc0329f92053005929f8704a864a507949bba70554cdb3d0","Size":4290308808},"65":{"Path":"quant_model_weights-00065-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3be35844a65fa6f732fd33121b535ac32849dba9a4efe210a697b089a7817daf","Size":4293735512},"66":{"Path":"quant_model_weights-00066-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"8987a437dc0d1afa84e36a6b3ea10673cef96faf6c74837683ca518a0f396e6e","Size":4291721408},"67":{"Path":"quant_model_weights-00067-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"56755eae30d82abc3a68f8ec7419a84ee59ec4c6470623336f7b6ae9aedbb346","Size":4290983856},"68":{"Path":"quant_model_weights-00068-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"5e4e0ed414fffa44afbd1041673c5440c8f3b2e0bf808b2458880185a83b0090","Size":4294451032},"69":{"Path":"quant_model_weights-00069-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3441a3e05af0ddba285b2e9e4311e6856f19ee55c18bb96f74f374c4506c4825","Size":4291046360},"7":{"Path":"quant_model_weights-00007-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"aff516055eda984ba4fb24e74991fec74b988540a98c039b8e555abfbc02bdaf","Size":4293652152},"70":{"Path":"quant_model_weights-00070-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"6aacc672833569d78e3d54efebcb2b653c41431142f75b82d36de1c2d2fd2b9a","Size":4294078744},"71":{"Path":"quant_model_weights-00071-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"5251d004e92bf48d938e2056a43d13d46bfa2a3255ab5d680afaf8628b96523b","Size":4293713472},"72":{"Path":"quant_model_weights-00072-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"80ea1f79d6765c7856e4169612aee257cb0c286dbac45f13935a44c343850bbd","Size":4291095728},"73":{"Path":"quant_model_weights-00073-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"294a393aae5d09e6a59445e660dd74c588ba2b3fe85769e5d58c78edc1187ee8","Size":4289413464},"74":{"Path":"quant_model_weights-00074-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d545e895643d473fcf04f719b8d06c7707efe8fd81043818cb109d8c7e2ca65a","Size":4294028792},"75":{"Path":"quant_model_weights-00075-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4070d82eb05c71a93feb1d6e1005465b22221cb0e407453848044fc4809a31c5","Size":2524863608},"76":{"Path":"quant_model_weights-00076-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"d03dc0bc551f6aeebdc5562b31b4b37c35a92d8d7e3f2a50651d676ad48b5e73","Size":4292426352},"77":{"Path":"quant_model_weights-00077-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"a2c4149b565cdb06e76d6f3a97a510a5851ce25b3f1475d12db46089410c5798","Size":4293625832},"78":{"Path":"quant_model_weights-00078-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"63d3e4ce17a2ef37fdd4abdebdf53c8503ac9c4ab69623800fb4351aaa3b0f72","Size":4293224880},"79":{"Path":"quant_model_weights-00079-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b9474bc6e6439f3014e7dda6299b093af9632cb847a5a11fc7b0317d698fbc4e","Size":4291721408},"8":{"Path":"quant_model_weights-00008-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"51c9cba1997a33f79b4fa7e0a443f81b2788562efbc6d82a4d1d48c7f7725f41","Size":4288411288},"80":{"Path":"quant_model_weights-00080-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"f66b4004ca15ba4ded86f9d8592930523554b26bc472ca922c55db1f2a0c7e5c","Size":4291721408},"81":{"Path":"quant_model_weights-00081-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"bd82ac33ceb67ed4fc2a4dc9dfd48669be989053b529409151259039924b4511","Size":4291721408},"82":{"Path":"quant_model_weights-00082-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4c9ba5950814e31fc960fc611d92d1c96b14072c43fe405c2b75255363f70f62","Size":4292225024},"83":{"Path":"quant_model_weights-00083-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"533bcff44fe3dba5a979ad1488237c8de3a9176224a41028a7fe0becc47ca96e","Size":4295025672},"84":{"Path":"quant_model_weights-00084-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"98966fe349a231dcf510fbc2266ae03e6e963243bed78802e17c22d21d68e493","Size":4293734656},"85":{"Path":"quant_model_weights-00085-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b700c64f27db97262fc7053cc3694cb240cd9551708d965aafd2920870869ffb","Size":4289362528},"86":{"Path":"quant_model_weights-00086-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"c96cd7d74b20b6b87f1d03916a37e51d2ce64419da8c67a699aa816d68686b49","Size":4294852808},"87":{"Path":"quant_model_weights-00087-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"733aee4cd22c313bddcb5538c88fb063fa7795abc3ce2de5cfe543e9c8487d3e","Size":4291721408},"88":{"Path":"quant_model_weights-00088-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"3e79309fd6be97f363826c5f16255847f654640ede4ce2b8cda429d90dc50efb","Size":4294913320},"89":{"Path":"quant_model_weights-00089-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"1eb2a29763d0ba435b59d8c29c6024980aff83e98a05bf3c73bcdc52db73dd26","Size":4289016328},"9":{"Path":"quant_model_weights-00009-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"12b07c1352bb1c74ef40e641e842219f90932eb998d1fed02c18c7bbb84ded40","Size":4252355656},"90":{"Path":"quant_model_weights-00090-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b88d2b98e0e85a03d35ed69fa2bac455432d0b34d42e47e0ab9bc610788bc01c","Size":4290063672},"91":{"Path":"quant_model_weights-00091-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"4e1cc7b094398324d7d998729abc5521d99367fe98b9c94f5b06d55aa21b29d3","Size":4289346528},"92":{"Path":"quant_model_weights-00092-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"75197aa8b78f20dee0110df1751b59fc6d1baae9545650bedc001f4438bba0b7","Size":4290897448},"93":{"Path":"quant_model_weights-00093-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"64f5e42397d78cd1eece5202391fb6cf388fb14119118ad7c78707a90e1ae1a7","Size":4290199184},"94":{"Path":"quant_model_weights-00094-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"663477fd09cb9df435e31bc282dd819f48722792c8d2da93b7d3a798bce35c6f","Size":4293713472},"95":{"Path":"quant_model_weights-00095-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"b7dadcf649c34d7d849cb081a123c6e76ad22a948de7d126998aefbd6fd05897","Size":4292225016},"96":{"Path":"quant_model_weights-00096-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"85ecb4edbf4acb0713f58da4ba195e98f6255a4ead323c76500434719eafdc56","Size":4294451032},"97":{"Path":"quant_model_weights-00097-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"df7bbe32719c916f3e34f8321a481878041ab9c6954c98bd38a090a28f14853c","Size":4292900080},"98":{"Path":"quant_model_weights-00098-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"c1314f9d795bf76fe794493914dde290976cbf17c50dfdeed1baa33ceea02c1f","Size":4291435888},"99":{"Path":"quant_model_weights-00099-of-00099.safetensors","Revision":"4f470ee4c91fc9ea2318501a051e6015995e295d","Sha256":"7a5f02f2719fc987b679e16145da18a0d1186ae4a68d50e5fb26b8632e6c8fa3","Size":2052296080}},"snapshot_unix":1796175688.4093335,"version":1}')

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
