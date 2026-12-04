import pathlib,json,statistics,collections,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e18443d79073-host79-v1');D=R/'BS32-diagnostic'
s=json.loads((R/'diagnostic-state.json').read_text());assert s['status']=='DIAGNOSTIC_CAPTURE_PASS' and s['revision']=='e18443d7907390374fadf9a43b0b6a6960558d12'
phases=json.loads((D/'phase-summary.json').read_text());cores=json.loads((D/'per-core.json').read_text());assert len(cores)==2688
roles=['sender','receiver_lower','receiver_upper','core40']
stages=['kernel_envelope','magic_rotate_envelope','entry_to_run','route_publish','route_read_including_wait','route_flag_wait','source_planning','relay_planning_including_route','first_hop_issue','direct_issue','relay_issue','sender_drain','receiver_planning_including_LL','LL_counts_conversion_and_writeback','receive_poll_load_output','receive_to_first_ready','receiver_drain','epoch_join_and_publish','run']
index={(x['group'],x['stage']):x for x in phases}
matrix=[[stage,*[round(index[(role,stage)]['assumed_us_mean'],3) if (role,stage) in index else None for role in roles]] for stage in stages]
traffic=[]
for role in roles:
 rows=[x for x in cores if ('core40' if x['core']==40 else x['role'])==role];assert rows
 traffic.append([role,len(rows),*[round(statistics.mean(x[k] for x in rows),2) for k in ['mte2_submissions','mte2_requested_bytes','mte3_submissions','mte3_requested_bytes']],min(x['mte2_submissions'] for x in rows),max(x['mte2_submissions'] for x in rows)])
longest=s['longest_core_records'];counts=collections.Counter((x['role'],x['core']) for x in longest)
result={'status':'EXISTING_P0_ANALYZED','sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'diagnostic_revision':s['revision'],'production_parent':'481dfd1d0e2b96e64200019bb415567a7356b52b','capture_count':48,'stage_columns':['stage',*roles],'mean_assumed_us':matrix,'traffic_columns':['group','core_records','MTE2_calls_mean','MTE2_bytes_mean','MTE3_calls_mean','MTE3_bytes_mean','MTE2_calls_min','MTE2_calls_max'],'traffic':traffic,'longest_duration_core_counts':[[a,b,n] for (a,b),n in counts.most_common()],'route_sha256':s['route_sha256'],'evidence':str(D),'no_new_device_launch':True,'limits':'same-core durations; us assumes1GHz; diagnostic overhead; nested stages overlap; issue is not DMA busy; traffic includes flags/epoch, excludes generic bank magic/diagnostic copyout'}
encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<3900;print(encoded)
