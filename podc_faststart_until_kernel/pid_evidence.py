"""Capture scoped command/parent evidence while device PIDs still exist."""
from datetime import datetime,timezone
import re
from ownership_guard import identity


def safe(argv):
 text=' '.join(argv)
 text=re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@',r'\1[REDACTED]@',text)
 return re.sub(r'(?i)((?:--)?[\w-]*(?:password|passwd|token|secret|api[_-]?key|authorization)[\w-]*(?:=|\s+))[^\s;]+',r'\1[REDACTED]',text)[:1800]


def capture(status):
 rows=[]
 for pid in sorted({pid for device in status['devices'] for pid in device['pids']}):
  try:
   row=identity(pid);row['command']=safe(row.pop('argv'))
   try:
    parent=identity(row['ppid']);parent['command']=safe(parent.pop('argv'));row['parent']=parent
   except (OSError,ValueError):row['parent_unavailable']=True
   rows.append(row)
  except (OSError,ValueError) as exc:rows.append(dict(pid=pid,unavailable=type(exc).__name__))
 return dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),processes=rows)
