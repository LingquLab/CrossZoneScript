import shared_jetty48_wqe32_build
import shared_jetty48_wqe32_run

if __name__=='__main__':
    try:
        shared_jetty48_wqe32_build.main()
    except SystemExit as error:
        if error.code not in (None,0):
            raise
    shared_jetty48_wqe32_run.main()
