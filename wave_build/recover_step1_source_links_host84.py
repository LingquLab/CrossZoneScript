"""Recover only the failed Step1 source closure; preserve all prior effects."""
from pathlib import Path
import os
HERE=Path(__file__).resolve().parent
local=Path.cwd()/'step1-source-link-recovery-local-v2'
assert not local.exists(),'Recovery local state exists; inspect without replay'
local.mkdir();os.chdir(local)
prepare=(HERE/'prepare_step1_baseline_host84.py').read_text()
assert prepare.count("with tarfile.open(archive,'w:gz') as t:")==1
prepare=prepare.replace("with tarfile.open(archive,'w:gz') as t:","with tarfile.open(archive,'w:gz',dereference=True) as t:")
prepare=prepare.replace('ep16-gate0-step1-host84-bs256-v1','ep16-gate0-step1-host84-bs256-v2')
prepare=prepare.replace('baseline-source-host84.tar.gz','baseline-source-host84-v2.tar.gz')
main=(HERE/'run_step1_four_bs256_host84.py').read_text()
needle="runpy.run_path(str(HERE/'prepare_step1_baseline_host84.py'),run_name='__main__')"
assert main.count(needle)==1
main=main.replace(needle,"exec(PREPARE,dict(__file__=str(HERE/'prepare_step1_baseline_host84.py'),__name__='__main__'))")
main=main.replace('ep16-gate0-step1-host84-bs256-v1','ep16-gate0-step1-host84-bs256-v2')
compile(prepare,'baseline-source-closure-recovery','exec');compile(main,'step1-controls-recovery','exec')
exec(main,dict(__file__=str(HERE/'run_step1_four_bs256_host84.py'),__name__='__main__',PREPARE=prepare))
