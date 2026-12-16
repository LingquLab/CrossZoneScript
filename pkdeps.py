import pkowned
from pkmap import prepare
def rebuild(dst):
    prepare(dst)
    f=dst/'k2socket.py'
    s=f.read_text()
    anchor='if (( ${#others[@]} < 5 ));'
    assert s.count(anchor)==1
    block="""mkdir -p LABEL/recompiled
pids=()
for ix in "${!others[@]}"; do
    old="${others[$ix]}"
    rel="${old#$obj/}"
    rel="${rel%.o}"
    src="source/src/comm/$rel"
    test -r "$src"
    test -s "$old.d"
    if grep -q 'tilexr_sock_exchange.h' "$src" || { test -f "$old.d" && grep -q 'tilexr_sock_exchange.h' "$old.d"; }; then
        target="LABEL/recompiled/$ix.o"
        others[$ix]="$target"
        g++ "${incs[@]}" $flags -include LABEL/tools/socket/tilexr_sock_exchange.h -MD -MF "$target.d" -fPIC -c "$src" -o "$target" &
        pids+=("$!")
    fi
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
test "$failed" = 0
test "${#pids[@]}" -ge 5
for keep in "${others[@]}"; do
    if [[ "$keep" == "$obj/"* ]] && grep -q tilexr_sock_exchange.h "$keep.d"; then exit 54; fi
done
for dep in LABEL/recompiled/*.o.d; do grep -q 'LABEL/tools/socket/tilexr_sock_exchange.h' "$dep"; done
echo "header=extra_rebuilt_${#pids[@]}"
"""
    s=s.replace(anchor,block+anchor)
    f.write_text(s)
if __name__=='__main__':
    pkowned.prepare=rebuild
    pkowned.main()
