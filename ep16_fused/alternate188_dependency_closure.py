"""Copy known test-only Python dependencies into the private runtime, then resume preflight."""
import pathlib, runpy, shlex, subprocess, tempfile
from transport import find_ssh
SOURCE = "import importlib.metadata as metadata, pathlib, sys, tarfile\nfrom packaging.requirements import Requirement\npending=['pytest'];seen=set();distributions=[]\nwhile pending:\n name=pending.pop();key=name.lower().replace('_','-')\n if key in seen:continue\n seen.add(key);dist=metadata.distribution(name);distributions.append(dist)\n for text in dist.requires or []:\n  req=Requirement(text)\n  if req.marker is None or req.marker.evaluate({'extra':''}):pending.append(req.name)\nwith tarfile.open(fileobj=sys.stdout.buffer,mode='w|',dereference=True) as archive:\n added=set()\n for dist in distributions:\n  base=pathlib.Path(dist.locate_file('')).resolve()\n  for entry in dist.files or []:\n   path=pathlib.Path(dist.locate_file(entry)).resolve()\n   if not path.is_file() or not path.is_relative_to(base):continue\n   relative=path.relative_to(base)\n   if str(relative) in added:continue\n   added.add(str(relative));archive.add(path,arcname=str(relative),recursive=False)\n assert any(x.startswith('pytest/') or x=='pytest.py' for x in added),'pytest missing in dependency archive'\n assert any(x.startswith('py/') or x=='py.py' for x in added),'py dependency missing'\n"
TARGET = "\nimport json,pathlib,sys,tarfile\nroot=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');assert not (root/'bs512-noprof-v2').exists(),'Check prior test before resuming'\nsite=root/'runtime/lib/python3.11/site-packages';assert site.is_dir()\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as t:t.extractall(site,filter='data')\nassert (site/'pytest/__init__.py').is_file() and (site/'_pytest/__init__.py').is_file()\nprint(json.dumps({'private_test_dependencies':'COPIED','device_launch':False,'site':str(site)},separators=(',',':')))\n"
with tempfile.TemporaryFile() as archive:
    p = subprocess.run([*find_ssh('90.90.93.184'), '/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-compare-v4/candidate-runtime/bin/python -'], input=SOURCE.encode(), stdout=archive, stderr=subprocess.PIPE, timeout=60)
    assert p.returncode == 0, 'Dependency archive failed'
    assert archive.tell() < 30 * 1024 * 1024, 'Dependency archive too large'
    archive.seek(0)
    p = subprocess.run([*find_ssh('90.90.93.188'), 'python3 -c ' + shlex.quote(TARGET)], stdin=archive, capture_output=True, text=True, timeout=90)
    if p.returncode:
        raise RuntimeError(p.stderr[-700:])
    print(p.stdout.strip(), flush=True)
runpy.run_path(str(pathlib.Path(__file__).with_name('run_alternate188_v2.py')), run_name='__main__')
