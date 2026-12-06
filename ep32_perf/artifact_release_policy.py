"""Artifact acceptance is recorded before resource release, never inferred from exit0."""
REQUIRED={'completed16ranks_onecase','correctness_passed','noprof_no_dispatch_stats','original_clockgraph','rank_clocks16_100outputs_replay1','16replay_files','strict_samepin_input_audit','models_present_no_errors_validated','no_mismatch_captures','no_profiler_artifacts'}
SUMMARY='71cad37d120be95ab51125dadc36d083d15c9f028343ef6796aa26558cdb78a7'
CASE='36615028eecfae5af03ee4339600e7d72dbe4d4526b8ed20f3b3deb5532dfe10'
def admit_noprof(audit,summary_sha,case_sha):
 assert audit['process_exit']==0 and audit['artifact_status']=='PASS' and audit['missing']==[]
 assert set(audit['checks'])==REQUIRED and all(audit['checks'][k] is True for k in REQUIRED)
 assert audit['summary']['sha256']==summary_sha==SUMMARY
 assert audit['case_result']['sha256']==case_sha==CASE
 assert audit['wrapper_status']=='STOPPED' and audit['wrapper_post_idle'] is None

def split_release(artifact_pass,occupancy):
 released=occupancy.get('safe_to_use') is True and occupancy.get('summary',{}).get('idle')==16
 resource='IDLE' if released else occupancy.get('status','INDETERMINATE').upper()
 return dict(test_artifact_acceptance='PASS' if artifact_pass else 'FAIL',resource_release_status=resource,post_idle=True if released else None,overall='PASS' if artifact_pass and released else 'STOPPED',may_continue=bool(artifact_pass))
