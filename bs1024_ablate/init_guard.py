"""Accept only documented HCCL rank-loss errors after external interruption."""
import re

def classify(text,plog,external_nodes,rank_records):
 signals=[p for p in ['Traceback (most recent call last)','AssertionError:', 'RuntimeError:', ': error:', 'Segmentation fault','CONTINUOUS_OUTPUT_MISMATCH','REFERENCE_NOT_BITWISE_EQUAL','DRAIN_CALL_OUTPUT_MISMATCH'] if p in text]
 if not signals:return {'error_signals':signals,'safe_interrupted_init':False}
 runtime=[line.strip() for line in text.splitlines() if line.strip().startswith('RuntimeError:')]
 forbidden=re.search(r'AssertionError:|(?:ValueError|TypeError|NameError|KeyError|OSError|ImportError|ModuleNotFoundError):|: error:|Segmentation fault|MISMATCH|TIMER_OUTPUT_CHANGED',text)
 store_pattern=r"RuntimeError: \[([0-9]+)\] is setting up HCCL communicator and retrieving hcclUniqueId from \[0\] via c10d key-value store by key '0', but store->get\('0'\) got error: (?:Failed to recv, got 0 bytes\. Connection was likely closed\. Did the remote server shutdown or crash\?|Connection reset by peer)"
 store_matches=[re.fullmatch(store_pattern,line) for line in runtime]
 store_closed=bool(0 in external_nodes and not rank_records and not forbidden and runtime and all(match and 0<=int(match.group(1))<64 for match in store_matches) and 'in __init__' in text and 'get_hccl_comm_name' in text and 'test_mega_moe.py' in text and 'inference.py' in text and not re.search(r'run_fused|in run_forward|CONTINUOUS_OUTPUT|kernel execution failed|vector exception|cube exception',text,re.I))
 if store_closed:return {'error_signals':signals,'safe_interrupted_init':True,'retry_reason':'HCCL_unique_id_store_closed_or_reset_during_constructor_with_rank0_node_external_occupancy'}
 channel19=bool(external_nodes and not rank_records and not forbidden and runtime and all('HcclChannelAcquire(' in line and 'COMM_ENGINE_AIV' in line and 'failed: 19 (call network api fail)' in line for line in runtime) and 'in __init__' in text and 'HCCLSymmetricBuffer' in text and 'hccl.hpp:147' in text)
 if channel19:return {'error_signals':signals,'safe_interrupted_init':True,'retry_reason':'AIV_channel_acquire_network19_during_initialization_with_external_occupancy'}
 if rank_records or forbidden or not runtime or not all('hcclCommInitRootInfoConfig(' in line and 'error code is 1 (parameter error)' in line for line in runtime):return {'error_signals':signals,'safe_interrupted_init':False}
 if 'in __init__' not in text or 'get_hccl_comm_name' not in text:return {'error_signals':signals,'safe_interrupted_init':False}
 missing=[]
 for match in re.findall(r'failedRankIdList\[([0-9,\-]+)\]',plog):
  for part in match.split(','):
   ends=part.split('-')
   if len(ends)==1:missing.append(int(ends[0]))
   elif len(ends)==2 and 0<=int(ends[0])<=int(ends[1])<64:missing.extend(range(int(ends[0]),int(ends[1])+1))
   else:return {'error_signals':signals,'safe_interrupted_init':False}
 mismatch=re.search(r'rank_count\[(\d+)\] does not match rankSize_\[64\]',plog)
 safe=bool(missing and mismatch and 0<int(mismatch.group(1))<64 and all(0<=rank<64 and rank//8 in external_nodes for rank in missing))
 return {'error_signals':signals,'safe_interrupted_init':safe,'missing_rank_count':len(set(missing)),'missing_nodes':sorted({r//8 for r in missing})}
