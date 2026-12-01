"""Measure batch-tail fusion control and O6/O7 variants serially."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 original=template.PREP
 source=(HERE/'test_ubx_fusion.py').read_text()
 for variant in ['control','o6','o7','o6o7']:
  template.PREP=original
  s=source
  if variant!='control':
   s=s.replace("(HERE/'fusion_headers'/name).read_text()","(HERE/'fusion_headers'/('ubx_dispatch_batch_"+variant+".hpp' if name=='ubx_dispatch.hpp' else name)).read_text()")
  s=s.replace('ubx-fusion-mtu','ubx-batch-'+variant+'-mtu').replace('ubx-fusion-preparation','ubx-batch-'+variant+'-preparation').replace('ubx-fusion-restoration','ubx-batch-'+variant+'-restoration').replace('ubx-fusion-run','ubx-batch-'+variant+'-run').replace('/ubx-fusion-','/ubx-batch-'+variant+'-')
  ns={'__name__':'batch_variant','__file__':str(HERE/'test_ubx_fusion.py')}
  exec(compile(s,'batch-'+variant+'.py','exec'),ns)
  print('{"starting_variant":"'+variant+'"}',flush=True)
  ns['main']()

if __name__=='__main__':main()
