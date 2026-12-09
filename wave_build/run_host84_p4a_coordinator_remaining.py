"""Run remaining two P4-A configurations with restored coordinator readiness."""
from pathlib import Path
HERE=Path(__file__).resolve().parent
s=(HERE/'run_host84_p4a_bs256_screen.py').read_text()
needle="compile(source,'p4a-screen','exec')"
changes="""source=source.replace('780f97e3e21c4e84fe7252c6c615bdf5e824afd2','bcf31d007dae8c277de4a1538b17926b262eb438')
source=source.replace('ep16-wave-p4a-780f97e-host84-build-v1','ep16-wave-p4a-bcf31d0-host84-build-v1')
source=source.replace('measurements-p4a-screen-v1','measurements-p4a-coordinator-remaining-v1')
source=source.replace("('reduce8-mem-w32-o6','reduce8','mem',32,6),",'')
source=source.replace("len(d['cases'])==3","len(d['cases'])==2")
compile(source,'coordinator-remaining','exec')"""
assert s.count(needle)==1
s=s.replace(needle,changes)
exec(s,dict(__file__=str(HERE/'run_host84_p4a_bs256_screen.py'),__name__='__main__'))
