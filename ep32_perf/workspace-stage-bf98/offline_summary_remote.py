import pathlib,subprocess,json,hashlib,datetime,collections
R=pathlib.Path('/root/deepep-build-validation/smooth-stage-profile-bf98b50-capture-host79-20261206-v1/expert/group-BS32');state=json.loads((R/'dispatch-state.json').read_text());run=state['runs'][0]
assert state['status']=='CAPTURES_PASS_PENDING_SUMMARY' and run['status']=='PASS' and run['post_idle'] is True
assert run['capture_count']==run['raw_count']==48 and run['core_observations']==2688
build=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-bf98b50c4651-host79-v1');source=build/'source';pin='bf98b50c4651985f9cba6137ccf4fbda20f3438f'
assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==pin
assert not subprocess.check_output(['git','-C',str(source),'diff','HEAD','--name-only'],text=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
tool=source/'tests/elastic/summarize_ep16_smooth_profile.py';parser=source/'deep_ep/utils/ep16_smooth_profile_parse.py'
assert sha(tool)=='e6fcc54e195fc0bea782f0522526e2c134e964ee2677524d79d3d3524efd2f26'
assert sha(parser)=='dcf74418a433465fd1a1a06c800b0104d1cd7f99097f63b632bba764f417441f'
root=pathlib.Path(run['capture_root']);assert root.is_relative_to(R);out=R/'offline-stage-summary-v1';assert not out.exists(),'Existing summary: inspect saved result instead of rerunning'
p=subprocess.run(['/usr/bin/python3',str(tool),'--root',str(root),'--output-dir',str(out)],capture_output=True,text=True,timeout=120)
(R/'offline-summary-export.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Strict offline parser/export failed; preserve raw, no device retry'
s=json.loads((out/'summary.json').read_text());assert s['capture_count']==48 and s['core_observations']==2688 and s['observed_rank_count']==16 and s['observed_samples']==[0,1,2] and s['missing_ranks']==[]
assert all(s['samples_per_rank'][str(r)]==[0,1,2] for r in range(16))
raw=list(root.glob('rank_*/sample_*.raw.json'));assert len(raw)==48
for c in s['captures']:assert c['frequency_hz']==1000000000
fields=['SourceStageTicks','SourceLoadWaitTicks','SourceIssueTicks','SourceReuseTicks','RelayMirrorWaitTicks','RelayLoadTicks','RelayIssueTicks','SenderDrainTicks','ProbeTicks','PrepareTicks','QuantTicks','OutputIssueTicks','ReceiverReuseTicks','ReceiverLoadTicks','ResidentTicks']
result=dict(status='STRICT_OFFLINE_SUMMARY_PASS',native_pin=pin,wheel_sha256=run['wheel_sha256'],UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),capture_count=s['capture_count'],raw_count=len(raw),rank_count=s['observed_rank_count'],samples=s['observed_samples'],core_observations=s['core_observations'],measurement='Instrumented within-core spans and nested accumulators; assumed1GHz, not aligned Mean or global critical path',roles={},longest_local_core_distribution=s['longest_local_core_distribution'],files={n:{'path':str(out/n),'sha256':sha(out/n)} for n in ['cores.csv','summary.json','summary.md']})
for role,v in s['roles'].items():
 spans=[(k,x) for k,x in v['spans'].items() if k.endswith('_us') and k!='local_duration_us' and x['mean'] is not None]
 spans.sort(key=lambda x:x[1]['mean'],reverse=True)
 result['roles'][role]={'core_observations':v['core_observations'],'local_duration_us':v['spans']['local_duration_us'],'top_envelopes_us':dict(spans[:5]),'accumulated':{k:{'total_ticks':v['counters_total'][k],'mean_ticks':v['accumulated_ticks'][k]['mean'],'max_ticks':v['accumulated_ticks'][k]['max']} for k in fields},'counters':{k:v['counters_total'][k] for k in ['OutputRows','ResidentLoads','ProbeCalls','ProbeTasks','ReadyTasks','SourceTokens','DirectCalls','FirstHopCalls','RelayTokens','RelayCalls','SourceInputBytes','SourceOutputBytes','RelayOutputBytes','ReceiverInputBytes','ReceiverOutputBytes']}}
longest_roles=collections.Counter()
for c in s['captures']:
 core=c['longest_local_core'];role='sender' if core<24 else 'receiver_producer' if core<40 else 'receiver_relay' if core<46 else 'receiver_only';longest_roles[role]+=1
result['longest_local_role_distribution']=dict(longest_roles)
(R/'offline-summary-compact-result.json').write_text(json.dumps(result,indent=2))
assert len(json.dumps(result).encode())<18000
print(json.dumps(result,separators=(',',':')))
