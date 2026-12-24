import direct_firsthop_build
import direct_firsthop_run
if __name__=='__main__':
    try: direct_firsthop_build.main()
    except SystemExit as exc:
        if exc.code not in (None,0): raise
    direct_firsthop_run.main()
