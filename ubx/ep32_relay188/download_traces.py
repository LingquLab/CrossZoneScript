"""Copy and verify the completed TileXR profiling traces on the green machine."""

import hashlib
import json
import subprocess
import tarfile

MODES = ('single-direct', 'ab-local-first-dedup', 'ab-local-first-copy',
         'ab-cross-first-dedup', 'ab-cross-first-copy', 'dual-prefix')


def download(ssh, root, revision, batches, destination, work):
    source_files = {}
    for bs in batches:
        for mode in MODES:
            remote = f'results-bs{bs}/{mode}/tilexr-profile/perfetto_trace.json'
            source_files[remote] = (bs, mode, f'bs{bs}-{mode}-last-round.perfetto.json')
        source_files[f'results-bs{bs}/comparison.csv'] = (bs, None, f'bs{bs}-comparison.csv')

    archive_path = work / 'traces.tar.gz'
    command = 'tar -czf - -C ' + root + ' -- ' + ' '.join(source_files)
    with archive_path.open('wb') as out:
        process = subprocess.run(ssh + [command], stdout=out, stderr=subprocess.PIPE, timeout=100)
    (work / 'download.stderr.log').write_bytes(process.stderr)
    process.check_returncode()

    output = destination / ('ubx-ep32-relay-' + revision[:12])
    files = []
    with tarfile.open(archive_path, 'r:gz') as archive:
        members = archive.getmembers()
        if len(members) != len(source_files) or {item.name for item in members} != set(source_files):
            raise ValueError('incorrect trace set')
        for item in members:
            if not item.isfile() or not 0 < item.size <= 10 * 1024 * 1024:
                raise ValueError('unexpected trace size or type')
            bs, mode, filename = source_files[item.name]
            with archive.extractfile(item) as stream:
                data = stream.read()
            if mode is not None:
                doc = json.loads(data)
                metadata = doc['metadata']
                if (metadata['producer'], metadata['status'], metadata['present_stream_count'],
                        metadata['usable_stream_count'], metadata['dropped_record_count']) != ('tilexr', 'complete', 384, 384, 0):
                    raise ValueError('incomplete TileXR trace ' + item.name)
                for event_name in ('route_read', 'route_compute', 'planning', 'forwarding'):
                    if sum(event.get('ph') == 'X' and event.get('name') == event_name for event in doc['traceEvents']) != 384:
                        raise ValueError(f'missing {event_name} slices in {item.name}')
            elif not all(field in data.splitlines()[0] for field in (b'planning_data_prepare_us', b'planning_compute_us')):
                raise ValueError(f'missing planning split in BS{bs} CSV')
            files.append((output / filename, data))

    output.mkdir(parents=True, exist_ok=True)
    for path, data in files:
        if path.exists():
            if path.read_bytes() != data:
                raise FileExistsError(path)
        else:
            with path.open('xb') as out:
                out.write(data)
        if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(data).digest():
            raise OSError('saved file differs from server trace ' + str(path))
    return dict(path=str(output), perfetto_files=len(batches)*len(MODES), comparison_csvs=len(batches),
                streams_per_trace=384, dropped_records=0)
