"""对Windows瞬时文件占用进行有界重试，保持状态替换的原子性。"""
import json
import os
from pathlib import Path
import threading
import time


def write_state(path,state,attempts=5):
    path=Path(path)
    temporary=path.with_name(path.name+'.'+str(os.getpid())+'.'+str(threading.get_ident())+'.tmp')
    content=json.dumps(state,indent=2)
    for attempt in range(attempts):
        try:
            temporary.write_text(content,encoding='utf-8')
            temporary.replace(path)
            return
        except PermissionError:
            if attempt==attempts-1:raise
            time.sleep(.05*(2**attempt))
