import shared_jetty48_each48_wqe16_build
import shared_jetty48_each48_wqe16_run

if __name__=='__main__':
    try:
        shared_jetty48_each48_wqe16_build.main()
    except SystemExit as error:
        if error.code not in (None,0):
            raise
    shared_jetty48_each48_wqe16_run.main()
