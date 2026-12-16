from link32 import jump,prefix
jump(prefix+r'''
for i in 65 66 67 68; do echo $i
node $i docker exec -i megamoe_hzy_p257 bash -s <<'BODY'
d=$(ls -dt /dev/shm/mte32-????????/tests 2>/dev/null|head -1)
echo "$d"
test -n "$d" || continue
cd "$d"
ls -l probe.o run.log 2>/dev/null
grep -Eh 'error:|Error:|incomplete|bad_rows=[1-9]|Exception:|failed with|not found' compile.log run.log 2>/dev/null |head -4|cut -c1-155
grep -c 'bad_rows=' run.log 2>/dev/null || true
BODY
done
''')
