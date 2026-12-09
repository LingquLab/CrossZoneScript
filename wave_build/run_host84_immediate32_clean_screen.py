"""Fresh qualification after prior timing lacked process isolation evidence."""
from pathlib import Path
HERE=Path(__file__).resolve().parent
s=(HERE/'run_host84_p4a_bs256_screen.py').read_text()
needle="compile(source,'p4a-screen','exec')"
changes="""source=source.replace('780f97e3e21c4e84fe7252c6c615bdf5e824afd2','e68b80e566734de18392bc3bd81bbb49f7cce774')
source=source.replace('ep16-wave-p4a-780f97e-host84-build-v1','ep16-wave-p4a-e68b80e-host84-build-v1')
source=source.replace('measurements-p4a-screen-v1','measurements-p4a-immediate32-clean-v2')
compile(source,'immediate32-clean-screen','exec')"""
assert s.count(needle)==1
s=s.replace(needle,changes)
exec(s,dict(__file__=str(HERE/'run_host84_p4a_bs256_screen.py'),__name__='__main__'))
