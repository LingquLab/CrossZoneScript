import peer_four_build
import peer_four_each32_resume

def main():
    try:
        peer_four_build.main()
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    peer_four_each32_resume.main()

if __name__ == '__main__':
    main()
