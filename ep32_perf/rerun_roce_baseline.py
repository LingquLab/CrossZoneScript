"""Fresh EP32 BS32 RoCE baseline under reversible matched MTU."""
import json,pathlib,runpy,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import diagnose_dcd_mtu as mtu
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
 m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 change=mtu.CHANGE.replace('dcd-mtu-6473-once.json','roce-baseline-refresh-mtu-once.json')
 restore=mtu.RESTORE.replace('dcd-mtu-6473-once.json','roce-baseline-refresh-mtu-once.json')
 print(json.dumps({'mtu_alignment':m['remote']('90.90.93.81',change,150)}))
 try:
  source=(HERE/'run_roce433_pair.py').read_text().replace('roce433-pair81-86-','roce433-refresh81-86-')
  ns={'__name__':'baseline_refresh','__file__':str(HERE/'run_roce433_pair.py')}
  exec(compile(source,'baseline-refresh.py','exec'),ns);ns['main']()
 finally:
  print(json.dumps(m['remote']('90.90.93.81',restore,120)))

if __name__=='__main__':main()
