"""Build the exact Step 1 candidate and verify the existing fused baseline."""
import json

import node_tilexr_reduce1216 as source

PIN = '0d169414b9e080b3e9e487da66ee4caf33557dc7'
BASELINE = 'd6e8024294c9ea7f702bd06a7931bb9e490e447d'
TARGET = 'sentinel-tokenmajor1216'
RECIPE = source.ROOT / 'tokenmajor1216/build/recipe'


if __name__ == '__main__':
    source.PIN, source.TARGET, source.RECIPE = PIN, TARGET, RECIPE
    source.PINS = dict(original=source.CONTROLS['original'], sentinel=PIN)
    try:
        source.verify_source(source.ROOT / 'sentinel-castfuse1216', BASELINE)
        source.build()
    except Exception as error:
        print(json.dumps(dict(stage='TOKENMAJOR_BUILD_ERROR', error=type(error).__name__,
            detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
