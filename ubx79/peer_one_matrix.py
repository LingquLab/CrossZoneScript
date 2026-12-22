import peer_one_build
import peer_one_remaining

def main():
    try:
        peer_one_build.main()
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    peer_one_remaining.main()

if __name__ == '__main__':
    main()
