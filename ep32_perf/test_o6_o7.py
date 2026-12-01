"""Independent O6/O7 and combined measurements atop final-only fusion."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 original=template.PREP
 source=(HERE/'test_ubx_fusion_tail.py').read_text()
 for variant in ['o6','o7','o6o7']:
  template.PREP=original
  s=source.replace("(HERE/'fusion_headers'/name).read_text()", "(HERE/'fusion_headers'/('ubx_dispatch_"+variant+".hpp' if name=='ubx_dispatch.hpp' else name)).read_text()")
  # These headers already carry final-only CQE; do not transform a second time.
  a=s.index(" headers['ubx_dispatch.hpp']=")
  b=s.index(' patch=compat.PATCH',a)
  s=s[:a]+s[b:]
  s=s.replace('ubx-fusion-tail-v2','ubx-fusion-'+variant+'-v1')
  ns={'__name__':'variant','__file__':str(HERE/'test_ubx_fusion_tail.py')}
  exec(compile(s,'fusion-'+variant+'.py','exec'),ns)
  print('{"starting_variant":"'+variant+'"}',flush=True)
  ns['main']()

if __name__=='__main__':main()
