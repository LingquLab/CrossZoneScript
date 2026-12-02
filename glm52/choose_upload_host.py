# Copyright (c) 2026 TileXR Project.
# Select only a host whose read-only shared-file catalog has passed the caller's checks.
from concurrent.futures import ThreadPoolExecutor
import time

def select_upload_host(probe,ports=(31815,31414),*,attempts=3,backoff_seconds=5,on_result=lambda item:None):
    for attempt in range(attempts):
        def inspect(port):
            try:
                value=probe(port)
                item={'port':port,'attempt':attempt+1,'status':'PASS' if value['returncode']==0 else 'FAIL',
                      'exit_code':value['returncode']}
            except Exception as error:
                value=None
                item={'port':port,'attempt':attempt+1,'status':'UNKNOWN','error_class':type(error).__name__}
            return port,value,item
        with ThreadPoolExecutor(max_workers=len(ports)) as pool:rows=list(pool.map(inspect,ports))
        for port,value,item in rows:on_result(item)
        for port,value,item in rows:
            if item['status']=='PASS':return port,value
        if attempt+1<attempts:time.sleep(min(60,backoff_seconds*(attempt+1)))
    raise RuntimeError('no prepared host passed the shared-file catalog probe')
