"""Four remaining paired seeds; preserve first-round results and immutable versions."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 original=template.PREP
 source=(HERE/'run_clock_round1.py').read_text()
 for round_id,seed in [(2,20261129),(3,20261130),(4,20261201),(5,20261202)]:
  template.PREP=original.replace("'--seed','20261128'", "'--seed','"+str(seed)+"'")
  s=source.replace('clock-round1','clock-round'+str(round_id)).replace("'clock_aligned_round':1","'clock_aligned_round':"+str(round_id)).replace("'seed':20261128","'seed':"+str(seed))
  ns={'__name__':'paired_round','__file__':str(HERE/'run_clock_round1.py')}
  exec(compile(s,'clock-round'+str(round_id)+'.py','exec'),ns)
  print('{"starting_round":'+str(round_id)+',"seed":'+str(seed)+'}',flush=True)
  ns['main']()

if __name__=='__main__':main()
