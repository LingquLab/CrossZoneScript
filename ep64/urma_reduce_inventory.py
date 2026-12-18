import json
import resume as r

assert r.cfg["jump"] == "7.221.134.132" and r.cfg["port"] == 8120
assert r.hosts == ["7.248.102."+str(i) for i in range(57,65)]
def inspect(i):
    rc,out = r.run_node(i, """set -e
hostname >/dev/null
docker ps -a --format '{{.Names}} {{.State}}' | awk '$1=="deep_test" || $1=="deepep_test"'
for name in deep_test deepep_test; do
 if [ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" = true ]; then
  echo "$name"
  docker exec "$name" bash -lc 'df -Pm /tmp /dev/shm | awk "NR>1 {print \\$6,\\$4}"; command -v python3 || :; for f in /usr/local/Ascend/cann*/set_env.sh /usr/local/python*/bin/python3 /opt/deepgemm-ep64 /tmp/deepep; do if test -e "$f"; then echo "$f"; fi; done'
 fi
done""",35)
    return {"node":57+i,"rc":rc,"checks":[s for s in out.splitlines() if s.startswith(("deep_test","deepep_test","/tmp ","/dev/shm ","/usr/local/","/opt/","/tmp/deepep"))]}
r.client=r.connect()
try:
    rows=r.many(inspect)
finally:
    r.client.close()
print(json.dumps(dict(jump=132,nodes=rows)))
if any(row["rc"] for row in rows): raise SystemExit(1)
