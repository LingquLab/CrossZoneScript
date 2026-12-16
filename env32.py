from link32 import jump,prefix
jump(prefix+r'''
for i in 53 54 55 56; do echo $i; node $i "npu-smi info | grep -c 'No running'; docker image inspect -f '{{.Id}}' deepep_test_zzy:a-ep64-20261213|cut -c8-20" </dev/null; done
for i in 54 53 55 56; do echo $i; node $i bash -s <<'NODE'
ls /dev/davinci* /dev/devmm* /dev/hisi* |head -15
find /share/deepep-test-r207-fydzY3or/workspace -maxdepth 3 -path '*/deep_gemm/_C*.so' |head -2
docker run --rm --network none --entrypoint bash deepep_test_zzy:a-ep64-20261213 -c 'ls -d /usr/local/Ascend/* /usr/local/python*; which python3; python3 -V'
NODE
done
''')
