"""Inspect model rank-selection metadata and the already saved profiler output."""
import ast
import pathlib

from common import report,ssh_script

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-pr228-profile')
matches=[]
for path in (repo/'PanGu').rglob('*.py'):
 if not any(w in str(path).lower() for w in ('config','profil','callback')): continue
 text=path.read_text(encoding='utf-8',errors='replace')
 if 'profile_ranks' not in text: continue
 tree=ast.parse(text)
 for n in ast.walk(tree):
  if isinstance(n,(ast.Assign,ast.AnnAssign)) and 'profile_ranks' in ast.unparse(n):
   matches.append({'file':str(path.relative_to(repo)),'line':n.lineno,'assignment':ast.unparse(n)[:650]})
report('pr228-profile-diagnosis',{'rank_selection_metadata':matches,
 'saved':ssh_script('ma-2','remote_pr228_profile_diagnose.py',timeout=90)})
