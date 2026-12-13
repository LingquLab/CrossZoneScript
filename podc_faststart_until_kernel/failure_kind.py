"""Retry proven resource interruptions; retain and stop execution/correctness failures."""
CORRECTNESS=('Fast-start non-finite output','MTE reference non-finite output','URMA/MTE reference mismatch','Repeated output differs','Measured output differs','Expert counts mismatch')
DEVICE=('aicore exception','aivector exception','vector core exception','kernel task failed','device task exception','memory out of bounds','507035','507015','507014')


def classify(nodes):
 rows=[r for n in nodes for r in n.get('rows',[])]
 errors=[r for r in rows if r.get('error_type')]
 text='\n'.join(str(r.get('error_head',''))+'\n'+str(r.get('error','')) for r in errors)+'\n'+'\n'.join(line for n in nodes for line in n.get('kernel_indicators',[]))
 launched=any(r.get('fused_launch_requested') for r in rows)
 completed=sum(bool(r.get('faststart_kernel_completed')) for r in rows)
 conflict=any(n.get('abort_request',{}).get('reason')=='unknown_occupancy_or_mapping' for n in nodes if n.get('abort_request'))
 if any(marker in text for marker in CORRECTNESS):kind='kernel_correctness_failure'
 elif any(marker in text.lower() for marker in DEVICE):kind='kernel_execution_failure_suspected'
 elif 'compilation disabled' in text.lower() or 'compilation is disabled' in text.lower() or 'forbidden-compile' in text.lower():kind='offline_cache_failure'
 elif conflict:kind='resource_conflict'
 elif all(n.get('exit_code')==0 for n in nodes) and len(rows)==64 and all(r.get('pass_') and r.get('stage')=='complete' for r in rows):kind='completed'
 elif launched:kind='failure_after_kernel_launch_unclassified'
 else:kind='initialization_or_harness_failure'
 return dict(kind=kind,retry=kind=='resource_conflict',kernel_launch_requested=launched,completed_kernel_rank_count=completed,errors=[dict(rank=r.get('rank'),stage=r.get('stage'),error_type=r.get('error_type'),error_head=r.get('error_head',r.get('error',''))[:1200]) for r in errors[:4]])
