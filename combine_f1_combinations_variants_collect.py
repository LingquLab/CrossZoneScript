"""Validate saved outputs of the unmodified unified candidate CLI on one node."""
from pathlib import Path
import json
import re


def collect_plain_node(root, run_root, node, expected_builds, selected=None):
    import run_combine_variants as variants
    from combine_each_clock_analyze import read_clock_rank
    assert run_root.is_dir() and run_root.is_relative_to(variants.ROOT)
    report_path=run_root/('node'+str(node)+'.json')
    report=json.loads(report_path.read_text())
    assert report['node']==node and report['master']=='7.248.102.61'
    names=list(variants.VARIANTS) if selected is None else [selected]
    assert list(report['phases'])==names
    checks={}
    for name in names:
        flags=variants.VARIANTS[name]
        phase=report['phases'][name];folder=variants.directory(name,False)
        expected={'variant':name,'flags':list(flags),'optimizations':list(variants.OPTIMIZATIONS[name]),'light':False,'hashes':variants.hashes(folder)}
        assert json.loads((folder/'variant.json').read_text())==expected
        assert phase=={**expected,'kernel':variants.KERNEL,'port':29930+list(variants.VARIANTS).index(name),
            'iterations':30,'warmup':10,'samples_us':phase['samples_us']}
        assert phase['hashes']==expected_builds[name]['hashes']
        assert set(phase['samples_us'])=={str(rank) for rank in range(node*8,node*8+8)}
        directories=list((run_root/name).glob('node*/result.json'))
        assert len(directories)==1,'LOCAL_RESULT_COUNT'
        logdir=directories[0].parent
        result=json.loads(directories[0].read_text())
        assert result['status']=='PASS' and result['node_rank']==node and result['world_size']==16
        assert result['iterations']==30 and result['ranks']==list(range(node*8,node*8+8))
        assert not result.get('cleanup_errors')
        plan=json.loads((logdir/'launch.json').read_text())
        for key,value in {'nnodes':2,'node_rank':node,'world_size':16,'master_addr':'7.248.102.61',
                          'master_port':phase['port'],'domain':0,'iterations':30,'warmup':10,
                          'clock_align':1,'clock_align_mode':'each'}.items():
            assert plan[key]==value, 'LAUNCH_PLAN_'+key
        assert [item['rank'] for item in plan['processes']]==list(range(node*8,node*8+8))
        clocks=[];passed=[];rounds=0
        for item in plan['processes']:
            rank=item['rank'];argv=item['argv']
            assert argv[0]=='msprof' and '--ai-core=off' in argv and '--task-time=on' in argv and '--aicpu=off' in argv
            assert str(folder/'combine_distributed_host') in argv
            assert argv[argv.index('--binary')+1]==str(folder/'combine.o')
            for key,value in {'tokens':'256','topk':'6','hidden':'5120','aivs':'16','shared':'0',
                              'nnodes':'2','node-rank':str(node),'local-rank':str(rank%8),
                              'iterations':'30','warmup':'10','clock-align':'1','clock-align-mode':'each'}.items():
                assert argv[argv.index('--'+key)+1]==value,'NATIVE_ARG_'+key
            assert '--rms' not in argv and '--fp32' not in argv
            path=logdir/('rank_'+str(rank)+'.log')
            text=path.read_text(encoding='utf-8',errors='strict')
            marker='POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations=30'
            assert sum(line.strip()==marker for line in text.splitlines())==1,'FINAL_PASS_MARKER'
            assert not re.search(r'^POOLED_COMBINE_FAIL|^COMBINE_TRACE',text,re.M),'WRONG_OR_FAILED_NATIVE_MODE'
            build=re.findall(r'^COMBINE_BUILD rank=(\d+) r3=(\d+) m2=(\d+) wqe=(\d+) f1=(\d+) s6=(\d+) b4=(\d+) trace_bytes=(\d+)\r?$',text,re.M)
            assert build==[(str(rank),str(flags[0]),str(flags[1]),str(flags[2]),*[str(v) for v in variants.OPTIMIZATIONS[name]],'0')],'NATIVE_BUILD_FLAGS'
            epochs=re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch=(\d+) blocks=\d+\r?$',text,re.M)
            assert list(map(int,epochs))==list(range(1,31)),'ROUND_COVERAGE'
            values=variants.durations(run_root/name/('prof_'+str(rank)),variants.KERNEL,30,10)
            assert values==phase['samples_us'][str(rank)],'SAVED_SAMPLE_MISMATCH'
            clocks.append(read_clock_rank(path,rank,10,30,False));passed.append(rank);rounds+=30
        checks[name]={'status':'PASS','node_rank':node,'passed_ranks':passed,'round_passes':rounds,
                      'cleanup_errors':[],'log_dir':str(logdir),'clock_checks':clocks}
    return {'status':'PASS','node_rank':node,'native_report':report,'report_path':str(report_path),
            'run_root':str(run_root),'checks':checks}
