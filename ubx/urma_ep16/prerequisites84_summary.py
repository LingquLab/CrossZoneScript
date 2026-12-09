"""Return a small summary of already saved .84 prerequisite evidence; perform no SSH work."""
import argparse,json
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 file=Path('urma-ep16-84-prerequisites.green.log');raw=file.read_bytes()
 row=json.loads(raw);assert 'topology' in row,'latest prerequisite scan has not saved its result'
 candidates=row.get('validation_candidates',[])
 def priority(item):
  name=Path(item['path']).name.lower()
  return (0 if 'record' in name or 'qualif' in name else 1,
   0 if any('pass' in s.lower() or 'correct' in s.lower() for s in item.get('selected_lines',[])) else 1)
 candidates=sorted(candidates,key=priority)
 topology=row['topology']
 output=dict(saved_bytes=len(raw),visited_files=row['visited_files'],search_truncated=row['search_truncated'],
  qualification_candidate_count=len(candidates),qualification_paths=[r['path'][:160] for r in candidates[:5]],
  mpi_paths=[s[:160] for s in row.get('binaries',[]) if Path(s).name in ('mpirun','mpiexec')][:2],
  hccl_binary=row.get('system_hccl_binaries',[None])[0],
  hccl_docs=[r['path'][:160] for r in row.get('hccl_documentation',[])[:2]],
  tools=row.get('tools',{}),topology={k:topology[k] for k in ('path','generation_exit_code','bytes') if k in topology})
 output['topology']['available']=bool(topology.get('bytes'))
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<2500
 print(text)

if __name__=='__main__':main()
