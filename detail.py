from link32 import jump,prefix
jump(prefix+r'''
node 65 docker exec -i megamoe_hzy_p257 bash -s <<'BODY'
cd /dev/shm/mte32-9ddae9e6/tests
head -32 run.log|cut -c1-210|head -c1950
grep -rhE '\[ERROR\]' ../log 2>/dev/null|head -5|cut -c75-320
BODY
''')
