"""只读确认本会话 Bridge 包版本、活动进程及配置的 CodeAgent 路径。"""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

SESSION = 'afead24b-6c40-4fa6-9445-79f964d565a1'


def package_root():
    # 当前 EXEC 位于 Bridge 的 .state 子树，版本取该子树所属包，禁止挑选最新安装版本。
    entries=[Path(globals().get('__file__',sys.argv[0])),Path(sys.argv[0]),Path.cwd()]
    for entry in entries:
        current=entry.resolve()
        for path in (current,*current.parents):
            if (path/'cross_zone/__init__.py').is_file():return path
    raise RuntimeError('ACTIVE_BRIDGE_PACKAGE_ROOT_NOT_FOUND')


def main():
    root=package_root()
    tree=ast.parse((root/'cross_zone/__init__.py').read_text(encoding='utf-8-sig'))
    version=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign)
        and any(isinstance(target,ast.Name) and target.id=='__version__' for target in node.targets))
    assert re.fullmatch(r'\d+\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)',version)
    ps=r'''
$ErrorActionPreference='Stop'
$all=@(Get-CimInstance Win32_Process)
$ancestors=@();$current=__PID__
for($i=0;$i -lt 20;$i++) {
 $p=$all|Where-Object {$_.ProcessId -eq $current}|Select-Object -First 1
 if(-not $p){break};$ancestors+=@([int]$p.ProcessId);$current=[int]$p.ParentProcessId
}
$bridges=@($all|Where-Object {$_.CommandLine -match '(?:^|\s)-m\s+cross_zone(?:\s|$)' -and $_.CommandLine -like '*__SESSION__*'}|ForEach-Object {
 $config=$null
 if($_.CommandLine -match '(?:^|\s)--config(?:\s+|=)("[^"]+"|[^\s]+)'){$config=$Matches[1].Trim('"')}
 [pscustomobject]@{pid=[int]$_.ProcessId;parent_pid=[int]$_.ParentProcessId;executable=$_.ExecutablePath;config_token=$config;is_ancestor=($ancestors -contains [int]$_.ProcessId);ancestor_distance=[Array]::IndexOf($ancestors,[int]$_.ProcessId)}
})
$agents=@($all|Where-Object {$_.Name -match '^codeagent(cli)?(?:\.exe)?$'}|ForEach-Object {
 [pscustomobject]@{pid=[int]$_.ProcessId;executable=$_.ExecutablePath}
})
@{bridge_processes=$bridges;codeagent_processes=$agents}|ConvertTo-Json -Depth 5 -Compress
'''.replace('__PID__',str(os.getpid())).replace('__SESSION__',SESSION)
    result=sp.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',ps],
                  capture_output=True,text=True,timeout=35)
    assert result.returncode==0,'BRIDGE_PROCESS_QUERY_FAILED'
    state=json.loads(result.stdout)
    bridges=state['bridge_processes']
    assert bridges,'BOUND_RUNNING_BRIDGE_NOT_FOUND'
    ancestors=[row for row in bridges if row['is_ancestor']]
    # Windows py.exe 启动器与实际 python.exe 可能同时保留 -m cross_zone 参数。
    selected=sorted(ancestors,key=lambda row:row['ancestor_distance'])[:1] if ancestors else bridges
    assert len(selected)==1,'BOUND_BRIDGE_PROCESS_AMBIGUOUS'
    bridge=selected[0]
    token=bridge['config_token'] or 'config.local.json'
    if re.match(r'^/[a-zA-Z]/',token):token=token[1]+':'+token[2:]
    config_path=Path(token)
    if not config_path.is_absolute():config_path=root/config_path
    config_path=config_path.resolve()
    config=json.loads(config_path.read_text(encoding='utf-8-sig'))
    # 只读取 agent_command 的可执行文件，不输出配置中的访问密钥、API 地址或其他参数。
    command=config.get('agent_command',['codeagent'])
    assert isinstance(command,list) and command and isinstance(command[0],str)
    executable=command[0]
    resolved=shutil.which(executable)
    if resolved is None and Path(executable).is_file():resolved=str(Path(executable).resolve())
    agent_args=[value for value in command if isinstance(value,str)
                and re.fullmatch(r'codeagent(?:cli)?\.(?:exe|cmd|bat|ps1)',Path(value).name,re.I)]
    if resolved is None and not agent_args:raise RuntimeError('CONFIGURED_CODEAGENT_EXECUTABLE_NOT_FOUND')
    print(json.dumps(dict(stage='ACTIVE_BRIDGE_AGENT_VERIFIED',bridge_version=version,bridge_package=str(root),
        bridge_pid=bridge['pid'],bridge_python=bridge['executable'],bridge_is_execution_ancestor=bool(ancestors),
        config_path=str(config_path),configured_agent_executable=executable,resolved_agent_executable=resolved,
        executable_exists=resolved is not None and Path(resolved).is_file(),codeagent_path_arguments=agent_args,
        path_lookup={name:shutil.which(name) for name in ('codeagent','codeagentcli','codeagentcli.exe')},
        running_codeagent_processes=state['codeagent_processes'])),flush=True)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='BRIDGE_AGENT_INSPECTION_FAILED',error=type(error).__name__,detail=str(error)[:220])),file=sys.stderr,flush=True)
        raise SystemExit(1)
