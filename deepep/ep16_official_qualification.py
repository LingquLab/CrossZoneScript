"""Pipe the bounded official qualification to node86 and retain transport output."""
import json,pathlib,subprocess
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-official-qualification';work.mkdir()
source=pathlib.Path(__file__).with_name('ep16_official_qualification_remote.py').read_text()
script='set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n/usr/bin/python3 - <<\'EP16_QUALIFICATION\'\n'+source+'\nEP16_QUALIFICATION\n'
argv=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c','ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout','520','--','bash','-s']
r=subprocess.run(argv,input=script.encode(),capture_output=True,timeout=550)
(work/'qualification.stdout').write_bytes(r.stdout);(work/'qualification.stderr').write_bytes(r.stderr)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-28000:]},ensure_ascii=True),flush=True)
assert r.returncode==0,'qualification did not pass; inspect retained evidence without rerunning'
