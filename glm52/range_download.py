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
