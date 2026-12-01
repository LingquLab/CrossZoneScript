import pathlib, hashlib, json, datetime

def make_probe(snapshot, root, xml_hash, port_probe=None, topology_probe=None):
    def ports_clear():
        for name in ('/proc/net/tcp','/proc/net/tcp6'):
            for line in pathlib.Path(name).read_text().splitlines()[1:]:
                v=line.split()
                if v[3]=='0A' and int(v[1].rsplit(':',1)[1],16) in (19090,19091):
                    raise RuntimeError('requested_control_port_busy')
    def topology_unchanged():
        assert not pathlib.Path('/etc/hccl_rootinfo.json').exists(),'rootinfo_file_appeared'
        x=pathlib.Path('/var/run/ascend-topologyd/virtualTopology.xml')
        assert hashlib.sha256(x.read_bytes()).hexdigest()==xml_hash,'topology_changed'
    def probe(owner=None,budget=8):
        value=snapshot(owner=owner,budget=budget)
        try:
            if owner is None:
                (topology_probe or topology_unchanged)()
                (port_probe or ports_clear)()
            else:
                owned,unknown=owner.active()
                if unknown:
                    raise RuntimeError('unknown_session_members')
                # An existing owner proves launch occurred. Even if owned is empty
                # during exit, own control sockets may still be releasing.
        except Exception as e:
            value['available']=False
            value['reason']='native_launch_admission:'+type(e).__name__+':'+str(e)
        record={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),**value}
        pathlib.Path(root,'monitor.json').write_text(json.dumps(record))
        return value
    return probe
