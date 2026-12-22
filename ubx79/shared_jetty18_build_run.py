import shared_jetty18_build
import shared_jetty18_run

if __name__=='__main__':
    try:
        shared_jetty18_build.main()
    except SystemExit as error:
        if error.code not in (None,0):
            raise
    shared_jetty18_run.main()
