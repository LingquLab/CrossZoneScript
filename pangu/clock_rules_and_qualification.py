"""Read model editing rules and the already-retained HCCL qualification metadata."""
import json
import pathlib

from common import report, ssh_script

repo=pathlib.Path('D:/cross_zone/pangu_sophon_pytorch-clock-sleepat')
names=['.claude/rules/python/coding-style.md','.claude/rules/python/testing.md',
       '.claude/skills/pangu-knowledge/SKILL.md','PanGu/AGENTS.md','PanGu/training/AGENTS.md',
       'PanGu/training/AGENTS.override.md','PanGu/monitor/AGENTS.md']
documents={name:(repo/name).read_text(encoding='utf-8') for name in names if (repo/name).is_file()}
report('clock-model-editing-rules',{'documents':documents})
report('clock-retained-qualification',ssh_script('ma-0','remote_clock_qualification.py',timeout=45))
