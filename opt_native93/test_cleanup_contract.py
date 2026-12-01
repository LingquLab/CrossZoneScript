import pathlib,tempfile,json,contextlib,io,unittest
CODE=pathlib.Path(__file__).with_name('cleanup_and_idle_remote.py').read_text()
class CleanupTests(unittest.TestCase):
 def probe(self,process=None):
  with tempfile.TemporaryDirectory() as d:
   r=pathlib.Path(d)/'run';r.mkdir();gr=r/'actual-guard';gr.mkdir();proc=pathlib.Path(d)/'proc';proc.mkdir()
   (r/'launch-once.json').write_text(json.dumps({'guard_root':str(gr),'nonce':'oldnonce'}))
   (gr/'owned-session.json').write_text(json.dumps({'pid':11,'sid':11,'start_ticks':10}))
   (gr/'guard-result.json').write_text('{"cleanup_confirmed":false}')
   (gr/'guard-events.jsonl').write_text('{"event":"owned_process","identity":{"pid":17,"start_ticks":20}}\n')
   if process:
    sid,tick,nonce,state=process;p=proc/'17';p.mkdir();fields=[state,'1','11',str(sid)]+['0']*16;fields[19]=str(tick)
    (p/'stat').write_text('17 (test) '+' '.join(fields));(p/'environ').write_bytes(('DEEPEP_CANN93_EXPERIMENT='+nonce).encode()+b'\0')
   code=CODE.replace("pathlib.Path('/proc').iterdir()",'pathlib.Path('+repr(str(proc))+').iterdir()')
   stream=io.StringIO()
   with contextlib.redirect_stdout(stream):exec(compile(code,'cleanup-fixture','exec'),{'OLD_ROOT':str(r),'PROBE_IDLE':False})
   return json.loads(stream.getvalue())
 def test_old_guard_false_is_preserved_but_current_cleanup_can_be_proved(self):
  v=self.probe();self.assertFalse(v['old_guard_cleanup_confirmed']);self.assertTrue(v['cleanup_confirmed_now']);self.assertFalse(v['signals_sent'])
 def test_old_nonce_live_blocks(self):self.assertFalse(self.probe((99,20,'oldnonce','R'))['cleanup_confirmed_now'])
 def test_unknown_session_member_blocks(self):self.assertFalse(self.probe((11,30,'different','S'))['cleanup_confirmed_now'])
 def test_reused_pid_not_mistaken_for_own(self):
  v=self.probe((99,30,'different','R'));self.assertTrue(v['cleanup_confirmed_now']);self.assertEqual(len(v['reused_historical_PIDs_not_owned']),1)
 def test_captured_identity_with_missing_nonce_still_blocks(self):self.assertFalse(self.probe((99,20,'different','S'))['cleanup_confirmed_now'])
 def test_zombie_does_not_hold_cleanup(self):self.assertTrue(self.probe((11,20,'oldnonce','Z'))['cleanup_confirmed_now'])
