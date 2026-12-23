import mixed_clos32_shuffle_build
import mixed_clos32_shuffle_run
if __name__=='__main__':
    try: mixed_clos32_shuffle_build.main()
    except SystemExit as e:
        if e.code not in (None,0):raise
    mixed_clos32_shuffle_run.main()
