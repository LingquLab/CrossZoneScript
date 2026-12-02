"""TileXR empty entry with verified EP16 MTE clock-policy experiment."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_empty_clock81_base as base
 sys.modules['run_empty_dispatch81_ep16']=base
 import run_tilexr_empty81 as test
 test.TILEXR_PATCH=test.TILEXR_PATCH.replace('tilexr-empty81-v1','tilexr-empty81-v2')
 test.main()
if __name__=='__main__':main()
