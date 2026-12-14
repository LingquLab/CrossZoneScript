ROOT='/home/hzy/test-runs/pr43-m128-mixedpods64-20261214'
ARTIFACT_ROOT='/home/hzy/test-runs/pr43-m128-smallbs64-20261214'
COMMIT='409f609c672d16b368ea97001daa91b7e8c94012'
CANN='/usr/local/Ascend/cann-9.3.0.P257'
GROUPS={g:['7.248.102.'+str(n) for n in numbers] for g,numbers in
        [('A32',range(53,57)),('B32',range(65,69)),('C32',range(61,65))]}
HOSTS=[h for group in GROUPS.values() for h in group]
PORTS={h:2222 if h.endswith('.53') else 22 for h in HOSTS}
CONTAINERS={h:('deepep_test' if h in GROUPS['C32'] else 'openeuler-vllm-ascend-26.3.0.B063' if h in GROUPS['B32'] else 'deepep_test_zzy') for h in HOSTS}
DEPENDENCIES='/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps'
