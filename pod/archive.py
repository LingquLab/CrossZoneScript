"""Prepare the pinned revision from checksum-verified public source archives."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path, PurePosixPath
import ssl
import tarfile
import urllib.request

DEPENDENCIES = [
    ('deep-jit','deepseek-ai/DeepJIT','18fe520b0473fc45d32d2f0e86923da707de19ab','14de8ba4b2628b08ebd95a63f85b9d8c096d7b8745646f7d0de72d0690584804'),
    ('magic_enum','Neargye/magic_enum','b233b96e49d371bad00300f59b5ba581100b8745','b074fa5fb039f81d793f95cbdd564482f6c2062b88517efc578763ace2f00abb'),
]
CACHE = Path.cwd()/'dispatch-verified'


def download(item):
    name, repo, sha, expected = item
    path = CACHE/(sha+'.tgz')
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        # Approved download-local TLS bypass; exact archive checksum was computed on blue with TLS verification.
        url='https://codeload.github.com/'+repo+'/tar.gz/'+sha
        request=urllib.request.Request(url,headers={'User-Agent':'MegaMoE-benchmark-prepare'})
        with urllib.request.urlopen(request,context=ssl._create_unverified_context(),timeout=35) as stream:
            data=stream.read(20000001)
        assert len(data)<20000000 and hashlib.sha256(data).hexdigest()==expected, 'ARCHIVE_CHECKSUM_MISMATCH'
        path.write_bytes(data)
    return name, path


def bundle(label, paths):
    output=CACHE/(label+'-bundle.tgz')
    with tarfile.open(output,'w:gz') as out:
        for key,prefix,include_only in [(label,'',False),('deep-jit','third-party/deep-jit/',True),('magic_enum','third-party/magic_enum/',True)]:
            with tarfile.open(paths[key],'r:gz') as source:
                for member in source:
                    parts=PurePosixPath(member.name).parts[1:]
                    if not parts: continue
                    assert '..' not in parts and not member.issym() and not member.islnk(), 'UNSAFE_ARCHIVE_MEMBER'
                    if include_only and parts[0]!='include': continue
                    member.name=prefix+'/'.join(parts)
                    out.addfile(member,source.extractfile(member) if member.isfile() else None)
    return output,hashlib.sha256(output.read_bytes()).hexdigest()
