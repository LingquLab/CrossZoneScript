
import re
m=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20)
(PREFLIGHT/'mapping.txt').write_text(m.stdout+m.stderr)
ids=[int(x.split()[0]) for x in m.stdout.splitlines() if len(x.split())>=5 and all(y.isdigit() for y in x.split()[:4])]
assert m.returncode==0 and sorted(ids)==list(range(16)), 'Mapped16 devices not proven'
for device in range(16):
 h=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10)
 (PREFLIGHT/('health-'+str(device)+'.txt')).write_text(h.stdout+h.stderr)
 assert h.returncode==0 and re.search(r'Health Status\s*:\s*OK',h.stdout), 'Device health gate failed'
validate_idle(after)
(PREFLIGHT/'artifact-admission.json').write_text(json.dumps(dict(artifact_result=ARTIFACT_AUDIT['artifact_result'],artifact_checks=ARTIFACT_AUDIT['artifact_checks'],missing=ARTIFACT_AUDIT['missing'],historical_wrapper_status=parent_wrapper['status'],historical_post_idle=parent_wrapper['runs'][0].get('post_idle'),historical_error=parent_wrapper['runs'][0].get('error'),summary_sha256=SUMMARY,case_sha256=CASE,cleanup_evidence_root=CLEANUP_EVIDENCE_ROOT),indent=2))
