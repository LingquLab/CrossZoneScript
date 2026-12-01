# Copyright (c) 2026 TileXR Project.
# Resume immutable files with bounded HTTP ranges, durable chunk records and a mandatory full-file hash.
import hashlib
import json
import math
import os
from pathlib import Path
import ssl
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

class RangeError(Exception):
    def __init__(self, category, *, http_status=None):
        super().__init__(category)
        self.category = category
        self.http_status = http_status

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
                *, workers=8, chunk_bytes=16777216, request_timeout=45):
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
                with urllib.request.urlopen(request, context=ssl._create_unverified_context(),
                                            timeout=request_timeout) as response:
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
        if isinstance(last, RangeError):
            raise last
        raise RangeError(type(last).__name__, http_status=getattr(last,'code',None)) from None
    missing = [index for index in range(total) if str(index) not in state['chunks']]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(fetch, missing))
    assert len(state['chunks']) == total
    if path.stat().st_size != size or sha_file(path) != expected:
        raise RangeError('full_manifest_hash_mismatch')
    return {'verified':True, 'bytes':size, 'sha256':expected,
            'adopted_prefix_bytes':state['adopted_prefix_bytes'], 'chunks':total}
