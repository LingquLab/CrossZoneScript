import pathlib,sys,hashlib,importlib.util,inspect,resource
p=pathlib.Path(BASE_GUARD)
assert hashlib.sha256(p.read_bytes()).hexdigest()==CANDIDATE_SHA
sys.path.insert(0,str(p.parent))
spec=importlib.util.spec_from_file_location('private_fixed_guard',str(p))
g=importlib.util.module_from_spec(spec);sys.modules[spec.name]=g;spec.loader.exec_module(g)
from admission import make_probe
assert 'probe' in inspect.signature(g.Guard).parameters
soft,hard=resource.getrlimit(resource.RLIMIT_NOFILE)
assert hard>=65536
resource.setrlimit(resource.RLIMIT_NOFILE,(65536,hard))
original=g.Guard
admission_probe=make_probe(g.snapshot,RUN_ROOT,XML_HASH)
class AdmissionGuard(original):
    def __init__(self,*args,**kwargs):
        kwargs['probe']=admission_probe
        super().__init__(*args,**kwargs)
g.Guard=AdmissionGuard
if __name__=='__main__':
    raise SystemExit(g.main())
