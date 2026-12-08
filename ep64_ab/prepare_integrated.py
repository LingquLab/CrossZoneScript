import json, pathlib, sys, tempfile
import contextlib, io
import run_pod94_99 as run
ROOT='/mnt/share/megamoe_ep64_integrated_e261'
run.SHARE_ROOT=ROOT
run.ENV_FILE=ROOT+'/worker_env.sh'
options={'action':'stage_and_prepare','bundle_name':'integrated-base.bundle','revisions':{'base':'16cdc6b21273b80d7020d841c647481fedc4e4a0','candidate':'25cd25c5044393bae81dcf0d4c4457bfb4b12a88'},'upstream_url':'https://github.com/baimangmang3/DeepGEMM-Ascend-public.git'}
f=pathlib.Path(tempfile.mkdtemp())/'args.json'
f.write_text(json.dumps(options))
sys.argv=[sys.argv[0],'--args-file',str(f)]
# This action only transfers sources, builds the Host extension and imports it on workers.
# It never calls device initialization, allocation, kernel launch or an occupancy-dependent test.
capture=io.StringIO()
with contextlib.redirect_stdout(capture):
    run.main()
report=json.loads(capture.getvalue().strip().splitlines()[-1])
assert report.get("status")=="PASS", "preparation failed; inspect saved green evidence"
print(json.dumps(report))
