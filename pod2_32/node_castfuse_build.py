"""从固定候选归档构建融合版本，保持原生 kernel 内容不变。"""
import json

import node_tilexr_reduce1216 as source

PIN = 'd6e8024294c9ea7f702bd06a7931bb9e490e447d'
TARGET = 'sentinel-castfuse1216'
RECIPE = source.ROOT / 'castfuse1216/build/recipe'


if __name__ == '__main__':
    source.PIN, source.TARGET, source.RECIPE = PIN, TARGET, RECIPE
    source.PINS = dict(original=source.CONTROLS['original'], sentinel=PIN)
    try:
        source.build()
    except Exception as error:
        print(json.dumps(dict(stage='CASTFUSE_BUILD_ERROR', error=type(error).__name__,
                              detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
