from pktest import prepare,root,sys,tempfile,Path
with tempfile.TemporaryDirectory() as tmp:
    dest=Path(tmp)
    prepare(dest)
    sys.path.insert(0,tmp)
    import whpairs as pair
    pair.ref=(root/'reference.txt').read_text().strip()
    assert pair.ref=='host-92cc8a77Final'
    pair.candidate='host-2d41b138Fan4'
    pair.digest='1d83a22a453a8b9dfc64af6238d626ee4bb18d4badaafe71e3f8f46439abc111'
    assert pair.w.r.parent==root
    check=pair.verify
    def verify(i):
        check(i)
        for folder in (pair.ref,pair.candidate):
            assert b'a5fda368ec31d068fcf26909bec08b823bb7e0656e0a193f13d1be775b481076' in pair.w.call(i,'sha256sum '+pair.w.root+'/'+folder+'/lib/libtilexr-collectives.so')
    pair.verify=verify
    print('I=Fan4 R=Final',flush=True)
    pair.main()
