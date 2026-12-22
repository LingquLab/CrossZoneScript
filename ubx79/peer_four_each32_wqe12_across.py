import peer_four_wqe12_build
import peer_four_each32_wqe12_across_resume

def main():
    try:
        peer_four_wqe12_build.main()
    except SystemExit as error:
        if error.code not in (None, 0):
            raise
    peer_four_each32_wqe12_across_resume.main()

if __name__ == '__main__':
    main()
