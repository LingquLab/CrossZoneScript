from link32 import jump,prefix
jump(prefix+r'''
for i in 67 68; do
echo $i
node $i docker exec -i megamoe_hzy_p257 bash -s <<'BODY'
cd /dev/shm/mte32-184543f8/tests
/usr/local/python3.12.13/bin/python3 -S - <<'END'
import re
s=open('run.log').read()
print('reports',s.count('bad_rows='),'timeouts',s.count('incomplete'))
for m in ['A2','A3','A4','B2','C1']:
    rows=re.findall(m+r' pair=(\d+)->(\d+) samples=(\d+) bad_rows=(\d+)',s)
    print(m,sorted(int(a) for a,b,c,d in rows),sum(int(c) for a,b,c,d in rows),sum(int(d) for a,b,c,d in rows),all(int(b)==int(a)+16 and int(c)==512 for a,b,c,d in rows))
END
BODY
done
''')
