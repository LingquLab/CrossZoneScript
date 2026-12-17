"""Read-only inspection of saved push-only preparation state on nodes 65-68."""
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import base, OPTS


NODE = r'''
import hashlib,json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
recipe=root/'pushonly1217/ep16/recipe'
expected=json.loads((recipe/'pushonly-expected1217.json').read_text())
sources=dict(original='original',fused='sentinel-castfuse1216',tokenmajor='sentinel-tokenmajor1216')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def manifest(path):return json.loads(path.read_text()) if path.is_file() else None
result=[]
for variant,name in sources.items():
 source=root/name;target=root/('pushonly1217-'+variant)
 original=manifest(source/'ep32-build-source.json')
 diagnostic=manifest(target/'ep32-build-source.json')
 row=dict(variant=variant,source_exists=source.is_dir(),source_manifest_exists=original is not None,
  source_revision=original.get('original_revision') if original else None,
  source_blue_header_matches={path:(source/path).is_file() and sha(source/path)==value for path,value in expected[variant]['original'].items()},
  target_exists=target.exists(),target_manifest_exists=diagnostic is not None,
  target_is_diagnostic=diagnostic.get('push_only_diagnostic',False) if diagnostic else False,
  target_header_hashes={path:sha(target/path) if (target/path).is_file() else None for path in expected[variant]['original']},
  target_blue_header_matches={path:(target/path).is_file() and sha(target/path)==value for path,value in expected[variant]['diagnostic'].items()},
  source_extension_exists=(source/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file(),
  target_extension_exists=(target/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file())
 if original:row['source_manifest_mismatches']=[path for path,value in original['kernel_sha256'].items() if not (source/path).is_file() or sha(source/path)!=value][:6]
 if diagnostic:row['target_manifest_mismatches']=[path for path,value in diagnostic['kernel_sha256'].items() if not (target/path).is_file() or sha(target/path)!=value][:6]
 row['links']=[dict(sub=sub,exists=(root/(name+'-ep16-work')/sub).is_dir(),
  diagnostic_exists=(root/('pushonly1217-'+variant+'-ep16-work')/sub).is_dir())
  for sub in ('install','TileXR/include/tilexr','TileXR/include/deep_gemm')]
 result.append(row)
base=root/'tokenmajor1216/ep16/recipe/bench.py'
print(json.dumps(dict(stage='PUSH_ONLY_PREPARATION_STATE',variants=result,
 base_bench_sha256=sha(base) if base.is_file() else None,
 recipe_files={name:(recipe/name).is_file() for name in ('bench.py','correctness_bench.py','run-case.sh','run-env.sh','benchmark-plan.json')})),flush=True)
'''


def main():
    node_program = '''import json,traceback
try:
 exec(compile(__SOURCE__,'<pushonly-state>','exec'))
except Exception as error:
 print(json.dumps(dict(stage='PUSH_ONLY_PREPARATION_QUERY_ERROR',error=type(error).__name__,
  detail=str(error)[:240],frames=[dict(function=frame.name,line=frame.lineno) for frame in traceback.extract_tb(error.__traceback__)[-4:]])),flush=True)
'''.replace('__SOURCE__', repr(NODE))
    program = 'import concurrent.futures as cf,json,shlex,subprocess as sp\n'
    program += 'opts=' + repr(OPTS) + '\nsource=' + repr(node_program) + '\n'
    program += '''def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(source)],capture_output=True,text=True,timeout=80)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 if r.returncode==0 and len(rows)==1:return dict(node=node,stderr_bytes=len(r.stderr.encode()),**rows[0])
 errors=[line[:240] for line in r.stderr.splitlines() if any(word in line for word in ('Error','Exception','Permission denied','Connection','No such file'))][-5:]
 return dict(node=node,stage='PUSH_ONLY_NODE_QUERY_FAILED',exit_code=r.returncode,json_rows=len(rows),stderr_bytes=len(r.stderr.encode()),errors=errors)
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='PUSH_ONLY_READ_ONLY_STATE',new_npu_tests=0,preparation_reexecuted=False,nodes=rows)))
'''
    result = sp.run([*base(), 'python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())')],
                    input=program, capture_output=True, text=True, timeout=105)
    root = Path('D:/1-code/261209_mega/profiling/1217_pushonly_ep16')
    log = next(root / ('preparation-state1217-' + str(index) + '.log') for index in range(1, 100)
               if not (root / ('preparation-state1217-' + str(index) + '.log')).exists())
    log.write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
    assert result.returncode == 0, 'READ_ONLY_STATE_RELAY_FAILED'
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1 and len(rows[0]['nodes']) == 4
    encoded = json.dumps(rows[0], separators=(',', ':'))
    assert len(encoded.encode('utf-8')) < 30000
    print(encoded, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('PUSH_ONLY_STATE_ERROR ' + type(error).__name__ + ': ' + str(error)[:240], file=__import__('sys').stderr)
        raise SystemExit(1)
