"""在任务目录复用 590f95e 的原生显式端口测试入口。"""


PORT_SOURCE_COMMIT = '590f95ee007bad5b4d3feee4b9873537a79ae51c'

PORT_TEST_SETUP = '''\
        if CONFIG['transport'] != 'mte':
            state=json.loads(subprocess.check_output(execute[:-2]+['state','deepep-tilexr-pr3'],timeout=15))
            source_tests=Path('/proc')/str(state['pid'])/'root/run/pr3-ep32-build/source/tests'
            stage_tests=local/'stage-source'/'tests'
            stage_tests.mkdir(parents=True)
            for item in source_tests.glob('*.py'):
                assert item.is_file() and item.stat().st_size <= 1024*1024, item.name
                shutil.copyfile(item,stage_tests/item.name)
            policy=Path('deep_gemm/mega/pod_union_policy.py')
            policy_bytes=(source_tests.parent/policy).read_bytes()
            assert hashlib.sha256(policy_bytes).hexdigest()=='07631ed523116e8e32600616f01fbd563932a753e2dc63c897cc7cbe305bb4a3'
            target_policy=stage_tests.parent/policy
            target_policy.parent.mkdir(parents=True)
            target_policy.write_bytes(policy_bytes)
            updates={
                'megamoe_tilexr_dispatch.py': (
                    'a07881373c0596293abb52723dea795df0da6a6bd5455f045fba489086adfe44',
                    '22e042bcd2cee7b1fe3242311087ba8d79b9aae0c41b17613fbf56cb7daeaee9',
                    [("                domain_options['hccl_group'] = native_group",
                      "                domain_options['hccl_group'] = native_group\\n                domain_options['urma_ports'] = getattr(args, 'urma_ports', 'auto')")]),
                'megamoe_domains.py': (
                    '0edb9bf34924438f0b34d576075d2c31d0ab42f2714b4471b3435c214c66599e',
                    'e75babf84dab97219da3ac79560780364ec86d2bf2febe2a072067bbd4f3acef',
                    [('hccl_group=None, allocation_capacity=0):', "hccl_group=None, allocation_capacity=0, urma_ports='auto'):"),
                     ("        self.group, self.combine_urma = group, combine_urma\\n        self.owns_hccl",
                      "        if urma_ports not in ('auto', '6', '6+2'):\\n            raise ValueError('原生URMA端口必须是auto、6或6+2')\\n        self.group, self.combine_urma = group, combine_urma\\n        self.owns_hccl"),
                     ('        self.handle = self.buffer = self.clock = None\\n        try:',
                      '        self.handle = self.buffer = self.clock = None\\n        self.transport_info = None\\n        try:'),
                     ('                self.handle.prepare_combine_urma([rank // 8 for rank in range(group.size())])',
                      "                self.handle.prepare_combine_urma([rank // 8 for rank in range(group.size())],\\n                                                {'auto': 0, '6': 6, '6+2': 8}[urma_ports])\\n                self.transport_info = dict(self.handle.combine_urma_info, requested=urma_ports)")]),
            }
            for name,(original_sha,updated_sha,edits) in updates.items():
                path=stage_tests/name
                original=path.read_bytes()
                assert hashlib.sha256(original).hexdigest()==original_sha, name
                text=original.decode('utf-8')
                for old,new in edits:
                    assert text.count(old)==1, name
                    text=text.replace(old,new)
                updated=text.encode('utf-8')
                assert hashlib.sha256(updated).hexdigest()==updated_sha, name
                path.write_bytes(updated)
                compile(text,name,'exec')
            source=inner+'/stage-source'
'''
