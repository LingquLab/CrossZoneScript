"""Read abort and ownership evidence from the explicit retry, without relaunch."""
import ast
import json

import environment_smoke_failure as evidence
import prepare

RUN = '20261214T051144Z-m128-bs256-environment-smoke'


def source():
    code = evidence.source().replace(
        "assert run=='20261214T042720Z-m128-bs256-environment-smoke'",
        'assert run==' + repr(RUN),
    )
    ast.parse(code)
    return code


def main():
    result = prepare.jump(source(), 65)
    assert result['run_id'] == RUN and result['test_relaunched'] is False
    payload = json.dumps(result)
    assert len(payload.encode()) < 60000
    (prepare.WORK / (RUN + '-abort-evidence.json')).write_text(
        json.dumps(result, indent=2), encoding='utf-8',
    )
    print(payload)


if __name__ == '__main__':
    main()
