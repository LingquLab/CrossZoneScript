"""NPU 进程采样解析与跨窗口去重；不推断未观测到的启动。"""
import re


def parse_pids(text, device):
    if re.search(r'^\s*(?:ERROR\b|Failed to\b|Permission denied\b)', text, re.I | re.M):
        raise ValueError('npu_smi_reported_query_error')
    if not re.search(r'\bNPU ID\s*:\s*' + str(device) + r'(?:\s|$)', text, re.I):
        raise ValueError('npu_id_header_unrecognized')
    labels = re.findall(r'\bProcess id\s*:\s*([^\r\n]*)', text, re.I)
    if not labels:
        return []
    pids = set()
    for label in labels:
        match = re.match(r'([1-9][0-9]*)(?:\s|$)', label.strip())
        if not match:
            raise ValueError('process_id_field_unrecognized')
        pids.add(int(match.group(1)))
    return sorted(pids)


class DeviceCounter:
    def __init__(self, state=None):
        state = state or {}
        self.initialized = bool(state.get('initialized', False))
        self.seen = set(state.get('seen', []))
        self.new = 0
        self.successful_samples = 0
        self.failed_samples = 0
        self.identity_missing_observations = 0
        self.last_process_count = None

    def observe(self, identities):
        if identities is None:
            self.failed_samples += 1
            self.last_process_count = None
            return
        identities = set(identities)
        self.successful_samples += 1
        self.last_process_count = len(identities)
        for token in identities:
            if token.endswith(':?'):
                self.identity_missing_observations += 1
        if not self.initialized:
            self.seen.update(identities)
            self.initialized = True
            return
        for token in identities - self.seen:
            prefix, birth = token.rsplit(':', 1)
            unknown = prefix + ':?'
            if birth != '?' and unknown in self.seen:
                self.seen.remove(unknown)
            elif birth == '?' and any(t.startswith(prefix + ':') for t in self.seen):
                continue
            else:
                self.new += 1
            self.seen.add(token)

    def state(self):
        return dict(initialized=self.initialized, seen=sorted(self.seen))

    def summary(self):
        return dict(new_processes=self.new if self.initialized else None,
            last_process_count=self.last_process_count,
            last_has_process=None if self.last_process_count is None else self.last_process_count > 0,
            successful_samples=self.successful_samples,failed_samples=self.failed_samples,
            identity_missing_observations=self.identity_missing_observations)
