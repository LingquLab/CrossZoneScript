import clos_six_peer_build
import clos_six_peer_run
if __name__=='__main__':
    try: clos_six_peer_build.main()
    except SystemExit as e:
        if e.code not in (None,0):raise
    clos_six_peer_run.main()
