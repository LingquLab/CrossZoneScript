"""只读返回.188十轮重试批次的持久化状态，不分析失败、不执行清理或测试。"""
import argparse
import json
from pathlib import Path
import re

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert re.fullmatch('[a-zA-Z0-9_-]{1,64}',args['batch_id'])
path=Path('server188-'+args['batch_id']+'.green.json')
out=dict(read_only=True,batch_exists=path.is_file())
if path.is_file():out['batch']=json.loads(path.read_text(encoding='utf-8'))
value=json.dumps(out,separators=(',',':'));assert len(value.encode())<11000
print(value)
