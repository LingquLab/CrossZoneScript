import shared_jetty48_build
import shared_jetty48_run

if __name__=='__main__':
    try:
        shared_jetty48_build.main()
    except SystemExit as error:
        if error.code not in (None,0):
            raise
    shared_jetty48_run.main()
