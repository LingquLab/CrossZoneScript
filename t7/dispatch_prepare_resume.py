"""Stage resume inputs for the exact same revision without touching original captures."""
import json
from dispatch_cluster import ROOT, node_command, remote

def prepare(nodes,pool,phase,previous,output):
    source=(ROOT/"dispatch_recover_cases.py").read_bytes()
    def inspect(item):
        index,node=item
        remote(node,node_command("cat > dispatch_recover_cases.py"),input=source,capture_output=True)
        data=remote(node,node_command('exec python3 -B dispatch_recover_cases.py "$PWD" "$@"',index,"inspect",phase,previous,output),
                    capture_output=True).stdout
        return set(json.loads(data))
    items=list(enumerate(nodes))
    observations=list(pool.map(inspect,items))
    accepted=sorted(set.intersection(*observations))
    payload=json.dumps(accepted).encode()
    (ROOT/(output+"-recovered-cases.json")).write_bytes(payload)
    def seed(item):
        index,node=item
        data=remote(node,node_command('exec python3 -B dispatch_recover_cases.py "$PWD" "$@"',index,"seed",phase,previous,output),
                    input=payload,capture_output=True).stdout
        if int(data)!=len(accepted):
            raise ValueError("Resume count differs across nodes")
    list(pool.map(seed,items))
    return len(accepted)
