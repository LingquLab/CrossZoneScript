"""Read only the fixed prestart retry's saved evidence."""
import build
import diagnose

build.ROOT += '-v2'
diagnose.TASK = 'podc-m128-prestarted-control-pipe-fixed-64p-20261214'
diagnose.WORK = diagnose.WORK / 'retry-v2'

if __name__ == '__main__':
    raise SystemExit(diagnose.main())
