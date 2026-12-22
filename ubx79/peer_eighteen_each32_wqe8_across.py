import peer_eighteen_build
import peer_eighteen_each32_wqe8_across_resume

def main():
    try:
        peer_eighteen_build.main()
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    peer_eighteen_each32_wqe8_across_resume.main()

if __name__ == '__main__':
    main()
