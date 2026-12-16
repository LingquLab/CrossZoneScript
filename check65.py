from link32 import jump,prefix
jump(prefix+r'''
for i in 65 66 67 68; do (
out=$(node $i bash -s 2>&1 <<'NODE'
ip -o -4 addr show bond0.700 |awk '{print $4}'
docker image inspect -f '{{.Id}}' deepep_test_zzy:a-ep64-20261213 2>/dev/null|cut -c8-20
docker ps --format '{{.Names}}' |grep -Ei 'deepep|megamoe' |head -4
ls /share/deepep-test-r207-*/workspace/urma-packet-probe-92a5508/deep_gemm/_C*.so >/dev/null 2>&1 && echo shared
for k in 1 2; do npu-smi info | awk '/No running/{n++} /^\| *[0-7] *\| *[0-9]+ *\|/{p++} END{print "free",n+0,"processes",p+0}'; sleep 2; done
NODE
) || true
printf '%s %s\n' "$i" "$(echo "$out"|grep -vE 'Authorized users|Warning: Permanently'|tr '\n' ' '|head -c400)"
) & done; wait
''')
