# Copyright (c) 2026 TileXR Project.
import re

def shard_number(name):
    match=re.fullmatch(r'quant_model_weights-(\d{5})-of-00099\.safetensors',name)
    return int(match.group(1)) if match else None

def owned_entries(entries,numbers):
    numbers=set(numbers)
    assert numbers<=set(range(1,100))
    return [entry for entry in entries if shard_number(entry['Path']) is None or shard_number(entry['Path']) in numbers]
