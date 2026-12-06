import pathlib,json,subprocess,hashlib
base=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-c93976d418b9-host79-v1')
baseline=pathlib.Path('/root/deepep-build-validation/probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v3/expert/group-BS64')
parent_build=json.loads((base/'build-result.json').read_text())
sha_file=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
source_head=subprocess.check_output(['git','-C',str(base/'source'),'rev-parse','HEAD'],text=True).strip()
assert not subprocess.check_output(['git','-C',str(base/'source'),'diff','HEAD','--name-only'],text=True)
parent_wrapper=json.loads((baseline/'dispatch-state.json').read_text())
assert parent_wrapper['status']=='STOPPED' and parent_wrapper['revision']==REV
validate_artifact(ARTIFACT_AUDIT,parent_build,source_head,sha_file(pathlib.Path(parent_build['wheel'])),sha_file(pathlib.Path(ARTIFACT_AUDIT['summary']['path'])),sha_file(pathlib.Path(ARTIFACT_AUDIT['case_files'][0]['path'])))
