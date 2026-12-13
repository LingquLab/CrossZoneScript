"""Classify visible NPU process owners; only this exact prepared run is permitted."""
from pathlib import Path

def inspect_ownership(status,root,run_id,proc_root=Path('/proc')):
 own=[];external=[]
 for pid in sorted({pid for device in status['devices'] for pid in device['pids']}):
  try:command=(proc_root/str(pid)/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  except FileNotFoundError:continue
  except OSError:external.append(dict(pid=pid,command='unreadable'));continue
  if str(root) in command and run_id in command:own.append(pid)
  else:external.append(dict(pid=pid,command=command[:700]))
 return dict(own_pids=own,external_pids=external)
