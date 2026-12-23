import mixed_closonly48_build
import mixed_closonly48_run
if __name__=='__main__':
    try: mixed_closonly48_build.main()
    except SystemExit as e:
        if e.code not in (None,0):raise
    mixed_closonly48_run.main()
