import peer_sixteen_build
import peer_sixteen_each32_wqe8_across_resume

def main():
    try:
        peer_sixteen_build.main()
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    peer_sixteen_each32_wqe8_across_resume.main()

if __name__ == '__main__':
    main()
