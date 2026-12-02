"""Measure through TileXR-native binary registration and Runtime V2 launch."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 import run_tilexr_empty81 as test
 test.TILEXR_PATCH=test.TILEXR_PATCH.replace('tilexr-empty81-v1','tilexr-empty81-v2')
 test.main()
if __name__=='__main__':main()
