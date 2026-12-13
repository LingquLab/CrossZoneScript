"""防止计划写718而实际控制器保留旧候选/wheel的回归。"""
import ast
import unittest

from prepare_e192_full_assets import ConfigureFull,CANDIDATE,CURRENT_WHEEL,LEGACY_CANDIDATE,LEGACY_WHEEL
from run_e192_full_window import validate_full_identity


class IdentityTests(unittest.TestCase):
    def test_legacy_controller_config_is_rebound_to_actual_current_identifiers(self):
        source=f"CANDIDATE={LEGACY_CANDIDATE!r}\nWHEEL={LEGACY_WHEEL!r}\ndef main(requested):\n config={{}}\n config.update(candidate=CANDIDATE,wheel_sha256=WHEEL)\n return config\n"
        transform=ConfigureFull();tree=transform.visit(ast.parse(source));ast.fix_missing_locations(tree)
        namespace={};exec(compile(tree,'identity-regression','exec'),namespace)
        self.assertEqual(transform.identities,2)
        self.assertEqual(transform.config_updates,1)
        config=namespace['main'](dict(window_seconds=1800,sdk_library_sha256='sdk',host_publish_dir='publish'))
        self.assertEqual(config['candidate'],CANDIDATE)
        self.assertEqual(config['wheel_sha256'],CURRENT_WHEEL)
        self.assertEqual(config['num_experts'],192)
    def test_preflight_rejects_actual_legacy_identity_even_when_plan_would_claim_current(self):
        good=dict(HOSTS=['7.248.102.'+str(i) for i in range(65,69)],CANDIDATE=CANDIDATE,WHEEL=CURRENT_WHEEL)
        validate_full_identity(good)
        for key,value in [('CANDIDATE',LEGACY_CANDIDATE),('WHEEL',LEGACY_WHEEL),('HOSTS',['7.248.102.57'])]:
            bad=dict(good);bad[key]=value
            with self.subTest(key=key),self.assertRaises(AssertionError):validate_full_identity(bad)
    def test_unknown_legacy_source_not_silently_rewritten(self):
        with self.assertRaises(AssertionError):ConfigureFull().visit(ast.parse("CANDIDATE='unexpected'"))
    def test_cached_preparation_candidate_and_wheel_rejected_before_host_boundary(self):
        source=f"CANDIDATE={LEGACY_CANDIDATE!r}\nWHEEL={LEGACY_WHEEL!r}\nHOSTS=['node0','node1']\ndef check(ready):\n assert [n['host'] for n in ready]==HOSTS and all(n['status']=='ready' and n['candidate']==CANDIDATE for n in ready)\n return 'host-boundary'\n"
        transform=ConfigureFull();tree=transform.visit(ast.parse(source));ast.fix_missing_locations(tree)
        namespace={};exec(compile(tree,'ready-binding-regression','exec'),namespace)
        self.assertEqual(transform.ready_wheel_checks,1)
        good=[dict(host=h,status='ready',candidate=CANDIDATE,wheel_sha256=CURRENT_WHEEL) for h in ('node0','node1')]
        self.assertEqual(namespace['check'](good),'host-boundary')
        for key,value in [('candidate',LEGACY_CANDIDATE),('wheel_sha256',LEGACY_WHEEL)]:
            bad=[dict(n) for n in good];bad[0][key]=value
            with self.subTest(key=key),self.assertRaises(AssertionError):namespace['check'](bad)


if __name__=='__main__':unittest.main()
