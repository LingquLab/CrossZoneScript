"""Independent saved-artifact gate; never changes historical wrapper state."""
REV='c93976d418b96ab41a710fe754ca38509233dd95'
WHEEL='ca9bcfe4cc393c8b4d906f265e6b2ad9e8cbc418e644aeba9dc67d40a78e871a'
SUMMARY='24bc95381876a036f520e1fb5d99d2adebc52f725294c415ecf4304207704087'
CASE='e51e0c46dcdedaf1aacc2dd9c3a2964bb2735d3a8edd7c9cdb0ac52e5a705ba7'
CHECKS={'summary_completed_16ranks_onecase','original_config','strict_saved_correctness','16ranks_100durations_50tails','800tails','original_statistics_consistent','case_clock','rank_audits_exact_input','rank_clock_acceptances','16saved_replays','models_present_no_errors_validated','16rank_exported_csv_100wait_100dispatch'}
def validate_artifact(audit,build,source_head,wheel_sha,summary_sha,case_sha):
    assert build['revision']==build['native_revision']==source_head==REV
    assert build['wheel_sha256']==wheel_sha==WHEEL and build['reference_profile_enabled'] is False
    assert audit['artifact_result']=='PASS' and audit['missing']==[]
    assert set(audit['artifact_checks'])==CHECKS and all(audit['artifact_checks'][k] is True for k in CHECKS)
    assert audit['summary']['sha256']==summary_sha==SUMMARY
    assert len(audit['case_files'])==1 and audit['case_files'][0]['sha256']==case_sha==CASE
    assert audit['wrapper_status']=='STOPPED' and audit['wrapper_post_idle'] is None
    assert audit['wrapper_error']=='AssertionError: Not all mapped devices idle at post-idle'
    assert audit['summary']['path']=='/root/deepep-build-validation/probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v3/expert/group-BS64/outputs/ep16-2x8p-c93976d4-host79-BS64-1796576365011214631/summary.json'

def validate_idle(snapshot):
    assert snapshot["idle"] is True and snapshot["indeterminate"] is False
    assert len(snapshot["devices"])==16 and {x["device"] for x in snapshot["devices"]}==set(range(16))
    assert all(x["state"]=="idle" and x["pids"]==[] for x in snapshot["devices"])
