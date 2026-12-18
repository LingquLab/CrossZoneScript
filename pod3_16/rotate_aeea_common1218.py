"""AEEA 的目标行公式；同时支持 CPU 标量和 benchmark 的 Torch Tensor。"""

KERNEL_SHA = 'f02ed3d4ea0609c29f09d462cf97567a9fc4aefb7f0d645e49d01e3083c4d203'


def target_rows(token, slot, mode, tokens=256, topk=6):
    if mode == 'A':
        return slot * tokens + token
    if mode == 'E':
        return 2 * (token * topk + (slot + token) % topk)
    raise ValueError('AEEA only supports modes A and E')
