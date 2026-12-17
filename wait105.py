from connection import jump
from prepare import work
raise SystemExit(jump(r"""
ssh -T -o BatchMode=yes root@7.248.102.57 'cd WORK && python3 -' <<'PY'
import pathlib, time, collections
def completed():
 return sum(len(list(d.glob('node*/rc')))==8 for d in pathlib.Path('.').glob('c105-*'))
initial=completed()
for _ in range(360):
 if completed()>initial or completed()==8: break
 time.sleep(10)
for d in sorted(pathlib.Path('.').glob('c105-*')):
 print(d.name, 'rc',dict(collections.Counter(x.read_text().strip() for x in d.glob('node*/rc'))),'json',len(list(d.glob('node*/results/rank*_tilexr_dispatch.json'))),'traces',len(list(d.glob('node*/results/phase/*/*.npy'))))
PY
for n in {57..64}; do
(
ssh -nT -o BatchMode=yes root@7.248.102.$n 'timeout 10 npu-smi info' | awk -v node="$n" '/Process id/{p=1} p && /^\|[[:space:]]*[0-9]/ {n++} END{print node,"table",p+0,"busy",n+0}'
) &
done
wait
""".replace('WORK',work),3690))
