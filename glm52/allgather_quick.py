REMOTE='"""Prepare or run eight task-owned ranks; the native runtime synchronizes all sixteen."""\nimport concurrent.futures\nimport hashlib\nimport json\nimport math\nimport os\nfrom pathlib import Path\nimport re\nimport signal\nimport select\nimport sys\nimport socket\nimport subprocess\nimport time\n\nWORK = Path(\'/root/.cache/benchmark-opt-f0e03742/768m7k16p-1\')\nRUN = WORK / task_parameters[\'run_id\']\nLAUNCHES = task_parameters[\'launches\']\nROUNDS = task_parameters[\'rounds\']\nWARMUP = task_parameters[\'warmup\']\nDIE0 = task_parameters[\'die0\']\nDIE1 = task_parameters[\'die1\']\nDESTINATIONS = task_parameters[\'destinations\']\nJETTYS = 7 + DIE0 + DIE1\nBUILD = WORK / task_parameters[\'build\']\nWQE_BYTES = task_parameters[\'wqe_bytes\']\nREPEAT = task_parameters[\'repeat\']\nBYTES_PER_PEER = WQE_BYTES * REPEAT\nBINARY = BUILD / \'aiv_urma_tilexr\'\nBOOTS = (\'c743450096d77437e25299a0f6d9b94a6945334b983fcdbbde44516b41d58ae6\', \'11504d55bbbe99aefbedfa1f9bf6b76f8df659f51defc36d584a2d0a9f5bcbd8\')\nassert task_node in (0, 1) and os.getuid() == 0\nassert hashlib.sha256(Path(\'/proc/sys/kernel/random/boot_id\').read_bytes().strip()).hexdigest() == BOOTS[task_node]\nproof = json.loads((BUILD / \'result.json\').read_text())\nassert proof[\'status\'] == \'PASS\' and proof[\'original_sources_unchanged\'] and proof[\'real_kernel_compilation\']\nassert proof[\'patch\'][\'public_operator\'] == \'write_bw_allgather\'\nassert hashlib.sha256(BINARY.read_bytes()).hexdigest() == proof[\'binary_sha256\']\n\n\ndef occupancy():\n    def probe(device):\n        try:\n            p = subprocess.run([\'npu-smi\', \'info\', \'-t\', \'proc-mem\', \'-i\', str(device)], capture_output=True, text=True, timeout=10)\n            pids = sorted(set(int(value) for value in re.findall(r\'Process id\\s*:\\s*(\\d+)\', p.stdout)))\n            recognized = bool(re.search(r\'NPU ID\\s*:\\s*\' + str(device) + r\'(?:\\s|$)\', p.stdout))\n            valid = p.returncode == 0 and (recognized or bool(pids))\n            return {\'device\': device, \'allowed\': bool(valid and not pids), \'pids\': pids, \'recognized\': recognized, \'exit\': p.returncode}\n        except subprocess.TimeoutExpired:\n            return {\'device\': device, \'allowed\': False, \'error_class\': \'TimeoutExpired\'}\n    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:\n        devices = list(pool.map(probe, range(8)))\n    return {\'kernel_launch\': False, \'devices\': devices, \'ready\': all(row[\'allowed\'] for row in devices)}\n\n\ndef owned():\n    result = []\n    marker = (\'BENCHMARK_OWNED_RUN=\' + str(RUN)).encode()\n    for path in Path(\'/proc\').glob(\'[0-9]*\'):\n        try:\n            if path.stat().st_uid == os.getuid() and (path / \'exe\').resolve() == BINARY and marker in (path / \'environ\').read_bytes().split(b\'\\0\'):\n                fields = (path / \'stat\').read_text().rsplit(\')\', 1)[1].split()\n                if fields[0] != \'Z\':\n                    result.append({\'pid\': int(path.name), \'start_ticks\': fields[19]})\n        except (OSError, ValueError):\n            pass\n    return result\n\n\ndef validate(rank, stdout, stderr):\n    assert \'kernel validation passed\' in stdout\n    assert \'host_data_validation=full\' in stdout and \'lightweight_mode=0\' in stdout\n    assert \'kernel validation failed\' not in stdout + stderr\n    rows = [(int(i), int(r), int(p)) for i, r, p in re.findall(r\'ROUND_VALIDATION iteration=(\\d+) round=(\\d+) passed=(\\d+)\', stdout)]\n    assert len(rows) == LAUNCHES * ROUNDS and sorted(rows) == [(i, round_index, 1) for i in range(LAUNCHES) for round_index in range(ROUNDS)]\n    metrics = []\n    for line in stdout.splitlines():\n        if not re.search(r\'PERF metric=allgather[^\\s]*write_bw(?:\\s|$)\', line):\n            continue\n        fields = dict(re.findall(r\'([A-Za-z_][A-Za-z0-9_]*)=([^\\s]+)\', line))\n        assert fields[\'timing\'] == \'device_cycles\' and int(fields[\'rank\']) == rank\n        assert fields[\'operator\'] == \'write_bw_allgather\'\n        assert int(fields[\'warmup\']) == WARMUP and int(fields[\'iterations\']) == LAUNCHES and int(fields[\'rounds_per_launch\']) == ROUNDS\n        assert int(fields[\'bytes_per_peer_per_launch\']) in (BYTES_PER_PEER, BYTES_PER_PEER * ROUNDS)\n        assert int(fields[\'bytes_per_rank_per_launch\']) == int(fields[\'bytes_per_peer_per_launch\']) * 15\n        assert int(fields[\'wqe_bytes\']) == WQE_BYTES and int(fields[\'block_dim\']) == JETTYS\n        numbers = {}\n        for key, value in fields.items():\n            if re.fullmatch(r\'[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?\', value):\n                parsed = float(value)\n                assert math.isfinite(parsed)\n                numbers[key] = parsed\n        assert numbers.get(\'max_rank_total_ms\', 0) > 0 and numbers.get(\'per_rank_GBps\', 0) > 0\n        metrics.append(numbers)\n    assert len(metrics) == 1 if rank == 0 else len(metrics) <= 1\n    return {\'correctness_validated\': True, \'execution_result_valid\': True, \'validation_rounds\': LAUNCHES * ROUNDS, \'measured_launches\': LAUNCHES, \'rounds_per_launch\': ROUNDS, \'native_performance_fields\': metrics[0] if metrics else {}}\n\n\ndef prepare():\n    RUN.mkdir(mode=0o700, exist_ok=False)\n    origin = WORK / \'config-4x8-d2-r20-1\'\n    op = json.loads((origin / \'op.json\').read_text())\n    assert hashlib.sha256((origin / \'op.json\').read_bytes()).hexdigest() == \'5f5cc9f38e9ed83897fe8aa7dbf5a41e3e5e067bc42e723c93300eb1de42b9f1\'\n    expected_micro = {\'die0_clos_jetty_num\': 4, \'die1_clos_jetty_num\': 8, \'jetty_num\': 19, \'clos_destinations_per_jetty\': 2, \'receiver_rotation_wqes\': 8, \'rounds_per_launch\': 20}\n    assert all(op[\'micro_arch_para\'][key] == value for key, value in expected_micro.items())\n    op[\'micro_arch_para\'].update(die0_clos_jetty_num=DIE0, die1_clos_jetty_num=DIE1, jetty_num=JETTYS, clos_destinations_per_jetty=DESTINATIONS, rounds_per_launch=ROUNDS)\n\n    assert op[\'data_para\'][\'rank_send_bytes\'] == 754897920 and op[\'data_para\'][\'wqe_size\'] == 7168\n    op[\'operator\'] = \'write_bw_allgather\'\n    op[\'data_para\'].update(wqe_size=WQE_BYTES, source_wqe_stride=WQE_BYTES,\n        destination_wqe_stride=WQE_BYTES, repeat_num=REPEAT,\n        rank_send_bytes=BYTES_PER_PEER * 15, wqes_per_slot=1)\n    op[\'micro_arch_para\'][\'receiver_rotation_wqes\'] = task_parameters[\'rotation\']\n    (RUN / \'op.json\').write_text(json.dumps(op))\n    project = Path(proof[\'source_project\'])\n    assert project.parent.parent == WORK and re.fullmatch(r\'allgather-source-[0-9]+\', project.parent.name)\n    source = project / \'src/runtime/aiv_urma_test_with_tilexr\'\n    if not (BUILD / \'config_probe\').is_file():\n        command = [\'g++\', \'-O2\', \'-std=c++17\', str(project / \'tests/config_probe.cpp\'),\n            str(source / \'common/config.cpp\'), \'-I\' + str(project / \'3rd/nlohmann_json/single_include\'),\n            \'-I\' + str(source / \'common\'), \'-o\', str(BUILD / \'config_probe\')]\n        with (BUILD / \'config-probe-build.log\').open(\'wb\') as log:\n            compiled = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=45)\n        assert compiled.returncode == 0, \'Candidate CPU config probe failed to compile\'\n\n    root_path = Path(\'/etc/hccl_rootinfo-01.json\')\n    expected_root_sha = (\'1f9d4a69da944e733a43f30d55f2cc440d5a0028bfa596661eadc02c84f5a50b\', \'82a5b10d4649cff0344ec4d254d69d6c7488c5ce74b333dff872e7db0feee8fb\')[task_node]\n    assert hashlib.sha256(root_path.read_bytes()).hexdigest() == expected_root_sha\n    route_proof = json.loads((WORK / \'route-diagnostic-1/result.json\').read_text())\n    selected = next(row for row in route_proof[\'rootinfo_candidates\'] if row[\'path\'] == str(root_path))\n    resolved = selected[\'native_route_resolution\']\n    assert selected[\'sha256\'] == expected_root_sha and resolved[\'topology_routes_resolved\'] == 56\n    assert len(resolved[\'devices\']) == 8 and all(row[\'port_count_2_available\'] and row[\'port_count_6_available\'] for row in resolved[\'devices\'])\n    system_sha = hashlib.sha256(Path(\'/etc/hccl_rootinfo.json\').read_bytes()).hexdigest()\n    (RUN / \'system-rootinfo-proof.json\').write_text(json.dumps({\'sha256\': system_sha, \'selected_source\': str(root_path), \'selected_sha256\': expected_root_sha}))\n    root = json.loads(root_path.read_text())\n    topology = root.get(\'topo_file_path\')\n    if isinstance(topology, str) and topology and not Path(topology).is_absolute():\n        resolved = (root_path.parent / topology).resolve()\n        assert resolved.is_file()\n        root[\'topo_file_path\'] = str(resolved)\n    topology_path = Path(root[\'topo_file_path\'])\n    topology_data = topology_path.read_bytes()\n    assert hashlib.sha256(topology_data).hexdigest() == selected[\'topology_sha256\']\n    (RUN / \'topology.json\').write_bytes(topology_data)\n    root[\'topo_file_path\'] = str(RUN / \'topology.json\')\n    (RUN / \'hccl_rootinfo.json\').write_text(json.dumps(root))\n    check = subprocess.run([str(WORK / \'route-diagnostic-1/rootinfo_probe\'), str(RUN / \'hccl_rootinfo.json\')], capture_output=True, text=True, timeout=10, check=True)\n    copied = json.loads(check.stdout)\n    assert copied[\'root_loaded\'] and copied[\'topology_routes_resolved\'] == 56 and all(row[\'port_count_2_available\'] and row[\'port_count_6_available\'] for row in copied[\'devices\'])\n    original = json.loads((origin / (\'config-rank-\' + str(task_node * 8) + \'.json\')).read_text())\n    for rank in range(task_node * 8, task_node * 8 + 8):\n        cfg = json.loads(json.dumps(original))\n        cfg[\'comm0\'][\'rank_range\'] = [rank % 8, rank % 8]\n        cfg[\'comm0\'][\'tilexr_rank\'] = rank\n        cfg[\'process0\'][\'engine0\'][\'comms\'][\'comm0\'] = [\'op\']\n        path = RUN / (\'config-rank-\' + str(rank) + \'.json\')\n        path.write_text(json.dumps(cfg))\n        p = subprocess.run([str(BUILD / \'config_probe\'), str(path)], capture_output=True, timeout=10)\n        assert p.returncode == 0 and not p.stdout.strip() and not p.stderr.strip()\n    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RUN.glob(\'*.json\')}\n    (RUN / \'input-hashes.json\').write_text(json.dumps(hashes))\n    return {\'status\': \'PREPARED\', \'kernel_launch\': False, \'node\': task_node, \'ranks\': list(range(task_node * 8, task_node * 8 + 8)), \'run\': str(RUN)}\n\n\ndef run():\n    for name, digest in json.loads((RUN / \'input-hashes.json\').read_text()).items():\n        assert hashlib.sha256((RUN / name).read_bytes()).hexdigest() == digest\n    resources = occupancy()\n    (RUN / \'launch-resources.json\').write_text(json.dumps(resources))\n    if not resources[\'ready\']:\n        return {\'status\': \'BUSY\', \'node\': task_node, \'kernel_launch_requested\': False, \'resources\': resources, \'remaining_task_processes\': []}\n    if task_node == 0:\n        listeners = []\n        try:\n            for port in (31820, 31881, 31920):\n                probe = socket.socket()\n                listeners.append(probe)\n                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n                probe.bind((\'141.62.19.18\', port))\n        except OSError as error:\n            import errno\n            if error.errno == errno.EADDRINUSE:\n                return {\'status\': \'BUSY\', \'node\': task_node, \'kernel_launch_requested\': False,\n                    \'reason\': \'CONTROL_PORT_BUSY\', \'port\': port, \'remaining_task_processes\': []}\n            raise\n        finally:\n            for probe in listeners:\n                probe.close()\n    setup = \'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\\nexec /usr/bin/env -0\'\n    captured = subprocess.run([\'/bin/bash\', \'--noprofile\', \'--norc\', \'-c\', setup], capture_output=True, timeout=15, check=True).stdout\n    env = {k: v for k, v in os.environ.items() if not k.startswith(\'TILEXR_\')}\n    for item in captured.split(b\'\\0\'):\n        if b\'=\' in item:\n            key, value = item.decode().split(\'=\', 1)\n            if key in (\'PATH\', \'LD_LIBRARY_PATH\', \'PYTHONPATH\') or key.startswith((\'ASCEND_\', \'CANN_\', \'HCCL_\', \'TOOLCHAIN_\')):\n                env[key] = value\n    env[\'LD_LIBRARY_PATH\'] = \'/usr/local/Ascend/driver/lib64/driver:\' + env.get(\'LD_LIBRARY_PATH\', \'\')\n    env.update(TILEXR_ENABLE_UDMA=\'1\', TILEXR_ENABLE_SDMA=\'1\', TILEXR_ENABLE_CREDIT_IPC=\'1\', TILEXR_COMM_ID=\'141.62.19.18:31820\', TILEXR_P2P_BARRIER_ADDR=\'141.62.19.18:31920\', TILEXR_UDMA_ROOTINFO_PATH=str(RUN / \'hccl_rootinfo.json\'), TILEXR_COMM_DOMAIN=\'61\', TILEXR_WARMUP_ITERATIONS=str(WARMUP), TILEXR_MEASURED_ITERATIONS=str(LAUNCHES), TILEXR_LIGHTWEIGHT_MODE=\'0\', TILEXR_DIAGNOSTICS=str(task_parameters.get(\'diagnostics\', 1)), TILEXR_UDMA_QP_ROUTE_SPEC=\',\'.join([\'port_count:2\'] * DIE0 + [\'port_count:6\'] * DIE1), BENCHMARK_OWNED_RUN=str(RUN))\n    print(json.dumps({\'event\': \'READY\', \'node\': task_node}), flush=True)\n    readable, _, _ = select.select([sys.stdin], [], [], 45)\n    token = sys.stdin.readline().strip() if readable else \'\'\n    if token != \'GO\':\n        return {\'status\': \'CANCELLED_BEFORE_LAUNCH\', \'node\': task_node, \'kernel_launch_requested\': False, \'remaining_task_processes\': []}\n    children = []\n    result = {\'status\': \'FAIL\', \'node\': task_node, \'kernel_launch_requested\': True, \'diagnostics_enabled\': bool(task_parameters.get(\'diagnostics\', 1)), \'started_unix\': time.time(), \'ranks\': []}\n    def interrupted(signum, frame):\n        raise InterruptedError(\'Task supervisor interrupted\')\n    for sig in (signal.SIGHUP, signal.SIGTERM):\n        signal.signal(sig, interrupted)\n    try:\n        for rank in range(task_node * 8, task_node * 8 + 8):\n            child_env = dict(env)\n            logs = RUN / (\'plog-rank-\' + str(rank))\n            logs.mkdir(mode=0o700)\n            child_env[\'ASCEND_PROCESS_LOG_PATH\'] = str(logs)\n            with (RUN / (\'rank-\' + str(rank) + \'.stdout\')).open(\'wb\') as out, (RUN / (\'rank-\' + str(rank) + \'.stderr\')).open(\'wb\') as err:\n                process = subprocess.Popen([str(BINARY), str(RUN / (\'config-rank-\' + str(rank) + \'.json\'))], cwd=RUN, env=child_env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)\n            start = Path(\'/proc\', str(process.pid), \'stat\').read_text().rsplit(\')\', 1)[1].split()[19]\n            children.append((rank, process, start))\n            (RUN / \'children.json\').write_text(json.dumps([{\'rank\': r, \'pid\': p.pid, \'start_ticks\': t} for r, p, t in children]))\n        deadline = time.monotonic() + task_parameters[\'timeout\']\n        while any(p.poll() is None for r, p, t in children):\n            if any(p.poll() not in (None, 0) for r, p, t in children):\n                break\n            if time.monotonic() >= deadline:\n                raise TimeoutError(\'Native benchmark deadline\')\n            time.sleep(0.2)\n    except BaseException as error:\n        result[\'error_class\'] = type(error).__name__\n    finally:\n        for sig in (signal.SIGTERM, signal.SIGKILL):\n            for rank, p, start in children:\n                if p.poll() is None:\n                    try:\n                        current = Path(\'/proc\', str(p.pid), \'stat\').read_text().rsplit(\')\', 1)[1].split()[19]\n                        if current == start:\n                            os.killpg(p.pid, sig)\n                    except (OSError, ProcessLookupError):\n                        pass\n            for rank, p, start in children:\n                if p.poll() is None:\n                    try:\n                        p.wait(timeout=2)\n                    except subprocess.TimeoutExpired:\n                        pass\n        for rank, p, start in children:\n            out = (RUN / (\'rank-\' + str(rank) + \'.stdout\')).read_text(errors=\'replace\')\n            err = (RUN / (\'rank-\' + str(rank) + \'.stderr\')).read_text(errors=\'replace\')\n            record = {\'rank\': rank, \'local_rank\': rank % 8, \'native_exit\': p.poll(), \'correctness_validated\': False, \'execution_result_valid\': False}\n            if p.poll() == 0:\n                try:\n                    record.update(validate(rank, out, err))\n                except Exception as error:\n                    record[\'validation_error_class\'] = type(error).__name__\n            if not record[\'execution_result_valid\']:\n                record[\'diagnostic_lines\'] = [line[:220] for line in (out + \'\\n\' + err).splitlines() if re.search(r\'configuration error|failed|failure|invalid|timeout|error while loading|undefined symbol\', line, re.I)][:3]\n            result[\'ranks\'].append(record)\n        result[\'remaining_task_processes\'] = owned()\n        result[\'system_rootinfo_unchanged\'] = hashlib.sha256(Path(\'/etc/hccl_rootinfo.json\').read_bytes()).hexdigest() == json.loads((RUN / \'system-rootinfo-proof.json\').read_text())[\'sha256\']\n        result[\'status\'] = \'PASS\' if len(result[\'ranks\']) == 8 and all(row[\'execution_result_valid\'] for row in result[\'ranks\']) and not result[\'remaining_task_processes\'] and result[\'system_rootinfo_unchanged\'] else \'FAIL\'\n        result[\'finished_unix\'] = time.time()\n        (RUN / \'result.json\').write_text(json.dumps(result))\n    return result\n\n\nphase_started = time.monotonic()\nif task_action == \'prepare\':\n    output = prepare()\nelif task_action == \'resources\':\n    output = occupancy()\nelif task_action == \'run\':\n    output = run()\nelif task_action == \'audit\':\n    output = {\'remaining_task_processes\': owned(), \'result_present\': (RUN / \'result.json\').is_file()}\nelse:\n    raise AssertionError(\'Unexpected task action\')\noutput[\'phase_elapsed_seconds\'] = time.monotonic() - phase_started\nprint(json.dumps(output))\n'
"""Reusable two-host AllGather launcher. Dedicated real-kernel build is reused."""
import argparse,concurrent.futures,contextlib,datetime,hashlib,json,logging,os,runpy,sys,tempfile,time,uuid,warnings
from pathlib import Path

def main():
 parser=argparse.ArgumentParser(description='Run AllGather on the two preconfigured hosts; default: 4+8 Clos Jettys, two destinations, 20 rounds, one launch, no warmup.')
 parser.add_argument('--die0',type=int,default=4);parser.add_argument('--die1',type=int,default=8)
 parser.add_argument('--destinations',type=int,default=2);parser.add_argument('--rounds',type=int,default=20)
 parser.add_argument('--launches',type=int,default=1);parser.add_argument('--warmup',type=int,default=0)
 parser.add_argument('--timeout',type=int,default=600)
 parser.add_argument('--build',default='allgather-build-3')
 parser.add_argument('--wqe-bytes',type=int,default=7168)
 parser.add_argument('--repeat',type=int,default=7021)
 parser.add_argument('--rotation',type=int,default=8)
 parser.add_argument('--diagnostics',type=int,choices=(0,1),default=1)
 args=parser.parse_args()
 assert 1<=args.die0 and 1<=args.die1 and args.die0+args.die1+7<=64
 assert 1<=args.destinations<=8 and 1<=args.rounds<=1024 and 1<=args.launches<=50 and 0<=args.warmup<=5 and 30<=args.timeout<=600
 assert args.build.startswith('allgather-build-') and '/' not in args.build and chr(92) not in args.build
 assert 1<=args.repeat<=16384 and 1<=args.wqe_bytes<=1048576 and 1<=args.rotation<=16384
 assert args.repeat*args.wqe_bytes<=50326528
 started=time.monotonic();state=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
 output_root=Path('C:/Users/l00654177/Desktop/拓扑信息/allgather');output_root.mkdir(parents=True,exist_ok=True)
 # Serialize local launches and keep cached script independent of passwords.
 lock=(state/'alltoall-quick.lock').open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
 import msvcrt
 try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
 except OSError:raise RuntimeError('Another quick launch is active') from None
 run_id='ag-quick-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:8]
 local=output_root/run_id;local.mkdir();parameters=vars(args).copy();parameters['run_id']=run_id
 receipt={'status':'FAIL','parameters':parameters,'result_directory':str(local),'hosts':[],'stage':'CONNECT','stage_seconds':{}}
 clients=[]
 # Preserve noisy dependency diagnostics locally so bridge output stays bounded.
 with (local/'controller.stderr').open('w',encoding='utf-8') as diagnostic,contextlib.redirect_stderr(diagnostic):
  try:
   warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
   access=state/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd'
   helpers=runpy.run_path(str(access))
   def connect_checked(host):
    for attempt in range(2):
     try:return helpers['connect'](host)
     except (helpers['paramiko'].SSHException, OSError) as error:
      receipt.setdefault('connection_failures',[]).append({'host':host,'attempt':attempt+1,'error_class':type(error).__name__})
      if attempt==1:raise
      time.sleep(3)
   # Serial authentication avoids a burst of concurrent login attempts.
   for host in helpers['TARGETS']:clients.append(connect_checked(host))
   for client in clients:client.get_transport().set_keepalive(30)
   receipt['stage_seconds']['connect']=time.monotonic()-started
   def execute(node,action):
    code='task_node='+repr(node)+'\ntask_action='+repr(action)+'\ntask_parameters='+repr(parameters)+'\n'+REMOTE
    stdin,stdout,stderr=clients[node].exec_command('python3 -',timeout=args.timeout+45)
    stdin.write(code);stdin.flush();stdin.channel.shutdown_write();out=stdout.read();err=stderr.read();exit_code=stdout.channel.recv_exit_status()
    (local/(str(node)+'-'+action+'.stdout')).write_bytes(out);(local/(str(node)+'-'+action+'.stderr')).write_bytes(err)
    row={'host':helpers['TARGETS'][node],'exit':exit_code}
    if exit_code==0:row['result']=json.loads(out)
    else:row['stderr_tail']=[line[:350] for line in err.decode(errors='replace').splitlines()[-5:]]
    return row
   def parallel(action):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda n:execute(n,action),range(2)))
   receipt['stage']='prepare';phase=time.monotonic();rows=parallel('prepare');receipt['prepare']=rows;receipt['stage_seconds']['prepare']=time.monotonic()-phase
   assert len(rows)==2 and all(row['exit']==0 and row['result']['status']=='PREPARED' for row in rows),'Preparation failed'
   def arm(node):
    code='task_node='+repr(node)+'\ntask_action='+repr('run')+'\ntask_parameters='+repr(parameters)+'\n'+REMOTE
    remote_path='/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/'+run_id+'/quick-supervisor.py'
    sftp=clients[node].open_sftp()
    try:
     with sftp.open(remote_path,'w') as stream:stream.write(code)
    finally:sftp.close()
    stdin,stdout,stderr=clients[node].exec_command('python3 '+remote_path,timeout=args.timeout+45)
    first=stdout.readline()
    if isinstance(first,bytes):first=first.decode('utf-8')
    event=json.loads(first) if first.strip() else {'event':'NO_READY_OUTPUT'}
    return {'node':node,'stdin':stdin,'stdout':stdout,'stderr':stderr,'first':first,'event':event}
   receipt['stage']='readiness';phase=time.monotonic();armed=[];arm_errors=[]
   try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
     futures=[pool.submit(arm,node) for node in range(2)]
     for future in futures:
      try:armed.append(future.result())
      except Exception as error:arm_errors.append(type(error).__name__)
    ready=len(armed)==2 and not arm_errors and all(row['event'].get('event')=='READY' for row in armed)
    receipt['readiness']=[{'host':helpers['TARGETS'][row['node']],'response':row['event']} for row in armed]
    receipt['readiness_errors']=arm_errors;receipt['stage_seconds']['readiness']=time.monotonic()-phase
    for row in armed:
     if row['event'].get('event')=='READY':
      row['stdin'].write('GO\n' if ready else 'CANCEL\n');row['stdin'].flush();row['stdin'].channel.shutdown_write()
    def finish(row):
     node=row['node'];tail=row['stdout'].read();err=row['stderr'].read();exit_code=row['stdout'].channel.recv_exit_status()
     raw=tail if row['event'].get('event')=='READY' else row['first'].encode()+tail
     (local/(str(node)+'-run.stdout')).write_bytes(raw);(local/(str(node)+'-run.stderr')).write_bytes(err)
     result={'host':helpers['TARGETS'][node],'exit':exit_code}
     if exit_code==0:result['result']=json.loads(raw)
     else:result['stderr_tail']=[line[:350] for line in err.decode(errors='replace').splitlines()[-5:]]
     return result
    receipt['stage']='run' if ready else 'readiness';phase=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:receipt['run']=list(pool.map(finish,armed))
    receipt['stage_seconds']['run']=time.monotonic()-phase
    receipt['audit']=parallel('audit')
    (local/'result.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    if not ready and not arm_errors and len(armed)==2 and any(row['event'].get('status')=='BUSY' for row in armed) and all(row['event'].get('event')=='READY' or row['event'].get('status')=='BUSY' for row in armed):
     assert all(row['exit']==0 and not row['result']['remaining_task_processes'] for row in receipt['audit'])
     receipt['status']='BUSY'
     raise RuntimeError('ENVIRONMENT_BUSY_BEFORE_ANY_KERNEL_LAUNCH')
    assert ready,'Both hosts must be ready; no kernel was launched'
    assert all(row['exit']==0 and row['result']['status']=='PASS' for row in receipt['run']),'Native run or validation failed'
    assert all(row['exit']==0 and not row['result']['remaining_task_processes'] for row in receipt['audit'])
   finally:
    for row in armed:
     if not row['stdin'].channel.closed:
      try:row['stdin'].close()
      except Exception:pass
   records=[record for node in receipt['run'] for record in node['result']['ranks']]
   assert sorted(r['rank'] for r in records)==list(range(16)) and all(r['execution_result_valid'] and r['validation_rounds']==args.launches*args.rounds for r in records)
   metrics=next(r for r in records if r['rank']==0)['native_performance_fields'];total=metrics['max_rank_total_ms']
   receipt.update(status='PASS',stage='COMPLETE',validated_ranks=16,validation_rounds_per_rank=args.rounds*args.launches,kernel_internal_ms_per_launch=total/args.launches,kernel_internal_ms_per_round=total/(args.launches*args.rounds),effective_per_rank_GBps=(args.wqe_bytes*args.repeat*15)*args.launches*args.rounds/(total*1000000),native_root_metrics=metrics,timing_scope='Device counters include pre-transfer barriers, communication and real self copy; exclude round data preparation/validation and Host enqueue; cold measurement with warmup=0',input_bytes_per_rank=args.wqe_bytes*args.repeat,output_bytes_per_rank=args.wqe_bytes*args.repeat*16,nonself_bytes_per_rank=args.wqe_bytes*args.repeat*15)
  except BaseException as error:
   receipt['error_class']=type(error).__name__;receipt['error_message']=str(error)[:300]
  finally:
   for client in clients:client.close()
   receipt['total_elapsed_seconds']=time.monotonic()-started
   # Connections were closed above; use fresh bounded read-only connections.
   collected=[]
   try:
    if 'prepare' in receipt:
     for node,host in enumerate(helpers['TARGETS']):
      client=connect_checked(host)
      try:
       sftp=client.open_sftp()
       try:
        for name in ['op.json']+['rank-'+str(rank)+'.'+suffix for rank in range(node*8,node*8+8) for suffix in ('stdout','stderr')]:
         try:
          with sftp.open('/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/'+run_id+'/'+name,'rb') as stream:raw=stream.read(2097153)
          assert len(raw)<=2097152
          target=local/('node'+str(node)+'-'+name if name=='op.json' else name);target.write_bytes(raw)
          collected.append({'file':target.name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)})
         except FileNotFoundError:pass
       finally:sftp.close()
      finally:client.close()
    receipt['local_log_files']=collected
   except Exception as error:receipt['log_collection_error_class']=type(error).__name__

   (local/'result.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
   lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1);lock.close()
 summary={key:value for key,value in receipt.items() if key not in ('prepare','run','audit','hosts','local_log_files')}
 summary['cleanup']=receipt.get('audit',[])
 report=json.dumps(summary,ensure_ascii=False);assert len(report.encode())<14000;print(report)
 if receipt['status'] not in ('PASS','BUSY'):raise SystemExit(1)

if __name__=='__main__':main()
