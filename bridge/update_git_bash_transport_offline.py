"""核对并备份当前 Bridge，更新固定版本的 Windows 指令解析代码；不重启进程或运行 NPU。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import base64
import zlib

COMMIT = '66b3cac5ff388f584bb9a3852a091b33c12faa3d'
SESSION = '8da52234-c88f-451d-95a1-fa33a978690b'
PAYLOAD = 'c-pNz4R_kcvVUbSJ?DZFz)s?Pxg|ZWLsQ@D*m>BweW$>sLRvtzkf<d5(Zv7#&Bv~^D+!F7=bU4Mc6N4lW_CVT`O@%`I87&i#gW`wC2<yeaoAnmH4a5%ME@?bB=9nkC2o|i;v^F?x|U(QlIi!tP17LF+$a+;HI*VrMI^6fB3zL!WEcuBUM}6p?=q@UG>U>HAz8TTA`GVa_dn9O7))gT5uoI4{%ySud_*!!;-%;c^>i|UCDR~|CKElBdP%U#QVnr@^y%oQlhc#Slm10pT)Sc5yO{*?^Uo8Wfyh4%&M(i8&rd~9jF>we;?DI8+`-4A!N2<h8ap1GUtCOnJ3s4>U>=N}yocwB?82^BK`2|vs4+b1{N{H4+V8v_7au3x&iKoI`}N!V(df5P!x=?`{(nv`PR`G&^8wuL%*J01_U~Ii9_C-4AKW`X>e=}3qJQ>&^6BXE7ep~?AS|ypKHPJDG}qqijGrR4G~@XE<Hw`3GTk$C<DFDSzW9<aa8GOg(jWBSpC3;K{r~ygzqqs!j3NO)hz98J+-xXDqip>29shmO`tj2bD>qxbGmtu8%PV#qHSLEVaKfMKIFs*&&CzJo7(4hRbLa2W#wI3r$4_v$M-v>}DUkc&<Z|-U(Zw&5<D=8lT4G0yf2#GGh+N*nV*iEJ5)khA>E4GR+k?$agXrrzP4?igvo{4L9*w#H>NM3{Tuz}wEb%G>y?od4zIH;-G4Zp$y+b+uw>kdWY&uVz=BUv|%1%C<oe%oQM;Cpf9sl`qCML)hnJ86lsk7xA@`~z+tzW*7F8uahzJ%Yi{e65wpS^?U@Y|ok@7J&8OLanVcprw}yz$`oY_{*glY`g(Xni2%0sNl5e1V@mdg8*9*V2EBpPvK#t2ZwY{)PW+w0^t455M0`B|yINd>DP}zVYyh2hU&Z??2a80LcwzU@d|Ot%oP|UfLoAd!l!wz(N`2dlmoai5DVHL=<Pj4a1g!<F+l*EOEpPhHpg>i4ueKPa?B*5{WZVv|<2c=&dt%8p^g{p#e7HGboEfR6s}WQo{3MQa6#S&;=q;Jx9&9Xzn$gZj!FTAZx+rws__YJI}`5FusvV%ds{{*nr+vbA_WM7gQ=lv${za^w|+Wfg(*~5xt&hb`*8Z(l(cF<}H9oOY^(4br{k}i+AVL@`fOWO$KR>^WBXaP0~^L3q}BG=T&3~#@}YBwJ$s<xEubB-zs}zz>bFia8{Zdq^8aEMq%Q*pc{3%h1zkrW$Hs5)B2PzM31W&cjI1;Mf*q~H_6hQAX~IRWx&9YeG#Ng_zgch<_5CluAWIHLqR^Y%etud;FzlKNl^3uxZzs%lO#?aIxp%$ek!zmQmZD?lejDd0#SaJ)tpg7J6s<=i>G21M01&}k|5F(D){1cwpwSYDMufkY0OoD^Y|ut56ApSp#ynuu&ZSOVRVB`*o^W!@oNzI@l7hgTZo@fdSEVJy*W@Mqp>}B<B5e#q#t|u_4UDPGTAe*llwEYoChz^e9Pyr#PQ(tXJt4`6l;|+tPZ*<R2BTANLP#Y)Q1P4VWVb5P^0%X8)wX8oU9fxw3tIBhphwhi08{?kfHp0BFMms<-{%HYng%v3U1+~P(<Y@rPW^*r7I8@s0|?aa<5R{uB68}wJgFQlBr&!;MdNJpcg?LXqO0=vHOK|L0<rQDF`xnhEr@S&yz}LYa07^2GROw+v28YL=f-+jCwd~Ktu$=Q4KJyl}PuhI)o&2-4!ymOf|6<gja*Gr1_go65+su4co*ZAAFbVr<&W{KjI*2Aqfun-RU17#mUMIl610&<E!3e9R+``<%CC^S|*eZKdsdkKIAOU21ab49e>!?0I4@YB6EXe?S-vnt1y>sF@P|D5)k_C?9MI>f`uVJ{0;)NfnbjWhshP}wPb=SP?0_#kKetTI7CEapo_Uth4bPl3!=3wDJ_T%Sr^G$u;qNn+eEIji;^g}f##~tkJL)xa};>7U+cBDY!z6gXzl4$>y%d66n!?B8O|=;s5vuA(s;m>6<Q^dtx!4d$zy}EXnQ;#!(aMNn!iol8}^?oxtiHs#j6%#bRHql0`xoaGo(>K33_RY=t4Pny*u;>KpsmoC9^NGg+%AI3MHi9x{%Pd>?E%WaXz~b2%@0?v4UV1qy8!-2+127VxpjY&f&N|h%s5QQNX!B)Q)Du%Jm1bw37O&7vt#03!!o%KB;mGsjp#Bv;kQGP!SDzZWM#MyJ71ZAxnW3nO1+jT%|nR2JWWoL{8k)3xeLyE~q3#L{JQwT*<q%cbOneDpzjeW^t1CKoQ#<oF1|h)a#lNTHVU3lG9BW?(>(gT4gf3GQuO;a-8l$-ul5@rdi8CpO=s(8L&8QEoGXzb7^O_A1N~b<>=E%GZn{x?so4ubk}~NLungrLbxV*WpNy`CZ>Tey@d<jp=&0edKM_RTCY2o7y{r~25V!6=Vkw*rYaYMx{>QK<4EFAVs`WotPuffM7J#rr4=!ow9!0Fih`&*yV4R6Zo3pT61YN-54YgP;Rg}JG&i~<Si*Y6$@dlIa-&9&UTF5SW`VK+0hb`1&#64|&4&||*<_u{2~_wR&h|y~1xJn41CC8J%auiJ;gLk#%Y5l1jx%#TfZn_WAq9?=*D?8J<{O@&52SToRU7`FNTYPblw)>BbfI%Voq?kPc@+|25O2XCqdRau!%hN`a9CDOd}ME3MF9;voNbj9hG!b5!oU!u6N!e6Y6fgH$spClUx^~2L^+)$EVoQlC_e$y3>z)O12Ne;&1Yy=<LiUJZ7q2lWE13|n!fKm>_c=_!p>AJv^q_0IPEg6nD`VKM@h6z+<TL2JS5kqEmm_JlAPrv->g{)!Vy!P1lrs#N(3<kiC?W1fj7-#-c_F}U=aB>Yx!GDWx=S)1*HgtSX%{TE(R!eXl()Cvl0K$m@)n~xfMj{ni|Ngc<9dO2}CwPx0=!1AiBSCDwP|m^%OW~Xn>5zB?Dw2&4C<M4b7A9hw0P@eJi24zqUwKd2AgaZOGC~^-f#eaBh9VRwKA+7<*Tk*HhYB?<uPmnrBriLgpF_GJXgH)u)L;SbZ+V=?1vz4yLtc7@{4;YIB|jrBNlrYHeVOu7pV{1~=`@PPK;``M8Y9u_IP4*r?8fm4~+|LodQW<uY_JhC%>&M}4+6l`sh2F6sjSj_~9%;cfsrYe&Zru&kj><6)}~V_l45ErBzpAw0&+m6o=)qnus7B`AjY6Uy?D9i?I-KGIzV{A|@`ImJMK{rm5~Q{R&7M%zlu>U<C`EB#aXN>?R0ITfVd#;T>oSg#NUESQFXApo+&2emN%q5P<X=di;M^QlS)>=fP1F}QrgXLiSe%?>3KY{deYxn`{r1QFGbNd=G%)a`|dM!FIwP=SNu0TKZCNxYC8@UkgbC3x7wRKQL#2E0dTT&pfn>PA5p`~^kD92XU`#LYsYI>9y}Pd#~`VrGVlGL@uMR-yq9fKn>KCM}{t@x+&z8-!@cz7%^d@9z+v^mVF2l3cD+T8N;;zb>F-jKUYpb|nxzT$t~)>oCs(8Tu*X9>6Bx1o(m<3J5>NG5`*7&bx*Ta)teK8v-;p#f$~ddA0x#txP>R@=eQT!BSGRgX^j<P<IE@4OsQAT(OE%VEQ#$jZ8w?xe1-rafgk#^7tE;fO!#%opB%M-^qt2m|`Z(KoLjbozS-@+QbO<5lT>0!h+0Z(^`5eucW`_L|c~-&}_OadKUL4q&`q)(0^GLl@6|45059v7!Z>@^N9uK``p&A;wY7*whfbNeQ5&CBKtW~u>QaL$Cv&07KH_+nk@_r!Ig|Ue11FB94eI-TI%$|2wJRtf+6c&Ut|~_9_)|n7sivQVtrit=kvkGqsvKuFgPEmq>K(Oj`F8kG<=8=NF8VL-f9AjpF~Rh>I@%p&x-+!w%~-<#L6G-4fyWd*BfHCI=!;{vJ9<dG;3#D?NTd=BZz7=hG(5j04TScz%D75ZJ8ouuF?ES@f1QB3}@W*DhJBHIOT|i1BRX^l(<Q&RtusA(W>4>(Jmgk6SH?^Rjlmjh*f#W`zZwtY86UNOlshCK|jgmQ^olSm=Ri5fekH?v3Mu;D{+}xxdhqUfTA46(B#75LD3+6bP%J<q+3E3-L$FIwC#NtDvDhfSw>+fDF4&8VrOq}%va%*TeU%j<!OtuURwHR@KznNtAM(yCdn#R-?UqtQEf19-9#B9FN&$a`KSJwl}&voK9DVplVBc1)GSx3@jb-qa74&4aAHgjKghZ~ML-2Dg&P$z;xpKCy1UY6xQpDJz@@)(gmQUw@o%(v!25aZD!zLQiKz(l+V;G_WXn7C|F?gv=I7p8iENYeE~7X)yZE&~P)LX^I7y2at|`LhnDU(CqqF1wDb7hjzK(WlT(%7IZodk1dIV)Qp7@fA8$w`t9gq_u_0!*AIh3jS04=0KM>#mHTO)nN5VJ3VZ2#KRv;T<;Rat^+a>|Vs0z_MsyYeaYcY=8oLvUwzS4NFULjA(^u1pFK%iT3a!50(!zG8&QJQA0NCg3=)+f1R>SZ8~;Dq?}iDUt35#D016AniT92i$@&?SVZQkl(lo1CwJOY?QXTBkQ?I62NK2W7HMr7(((CkY9cl1abpX3_M_b$@Y5_-IbIpfl+!Gz$`w(3K%n!SzhB5aD#|?BUIawI+>;*&t$S`1C2ejxnS#TQ50<h?zi?qYn8h+70Dnlb>T+n;3GxvLAL*EF5k+*+}R-OOvt$Kp$-ytFE)6P(&fZDFE}JLV-=Dp4{SvxCYZBR^+OX)B;;(el-G<I%*v^z;F<VA`M7fA0neZ9!_UsFGlQU<n6mNX00Q-`Rm&w4zQinj9lF9YYmT$K^DSm=Ho-({?Is>vhB^~^;skau$usB5ih%TscBAcl@%zJ)tz+l98y^|A#6uD{R(DEJ4nBVc(te!c@odAE@u4k+O+_Fu9B(c9GN7)f0?Ec?d(+ll7=*U){E-{b*d6;CuXgs1o$Rm;#Y@CA?XcoE>h@!Vzlf5aQN#-Z&%+bXjCj<g089Lj*iPM5kvhVLy#6+mWWf=L^#oZ#?D~6zns&?Le%JN=(%O|BVUM|XS67=<UJolp+26PN()A*6oWHp>Rjaql+qrGwgU-j-GS`)eu41$|L*lj`ss4GLY!jiCIF!niYqs;E@Elvh^l^Q3rID2Pmm|mBJev76CBVuhF&#wJP+v!F*}Q7l&DRNcB(d(CQih=cs40Y@YBImBw+1+pzj6RGh8lQWdl#^LU=Y@@w$^FEF*+&Fp1-NTGpO3FH3t#q7H3c)bD-#PfQJqq=|UYAEt5GNL;TBMubr*SQE?KWhWq1<S2=f75oT58YU?I3U}+exJVA>(VKbp#JE)Zmg{y^BthwX--p8mxZwv7~kNh<c_5Chekdl1kF0G|&c$>e_V$!R(Hs0lSEd$$DS7Eh<%@4nEKbo}Nt|ZrAD^+zx^Cdq+-gVbLOK(F|TT>5hg?c@=o}=1RMoBHSEN))McsQdd)j1x{Ey@!f=Pazb&MxHXs>?$`XbzW$p^qX=Pj~Fgm598kh!%IZ+u})^3Ygf^>scvmFv|zXIoA~bSW1Kb#plyYyF#N%qv#bX*OP$)7ZPr6?d37;Aq2$jn$80o0L^dnS<zgeC-v$#YC!8AlHX<Q2Q!t>LqL*JL~|(Awa;28@R)GRMUioKemNO@KHIX+O`Ke1P-0X_4E*<Y<V>x9#RRkjnjc-fNRzglYA9W>9_A9))ts6$=gUy}a_sbPx~*Xf({#f1j=U~5K<Ql_ifi5y+-1m<k`kca7E*9+UJ1Uh)Yk3ZJ9K)AyRxiAs<Fkb_==iVyZXkZU#0H5T>1t31F*g4hR*V31flO-=Rz6kvoPL}wzds3);7wl_gwQV8sP>T)M8Jo{Ge@Bd7$Pg+Nx|TPQF?Awz~UA(4k+0W)L&+g_@MRosupUV?!5TA?Ii`l_9@OG`%ATKuUL{OO1V^X{RnI*Z12S8lFfqw>$Ce_AdT9Xi*=tbQZywxGQ%Wz{^TdHYAhs#D1|IoH<+v>C$~O{aR@E`Wabec=L{5lE;b08}p#1K$`i#08Ai`fD3gK>wf`YHsyV2c$p~h=hAqu-#|$($M1LFcHi*O=ZpSea`d5phHr_(JK@KO<~P9d6Cv6AVv*Bef>w9HSZZ%)@iIh0hSPNr`knL+tlJWfzG}Xsp~Wx;1hS%w-|u>_-cUHh@KY!yOX}~KKwTP~EG6E8Mk0r5Ihd#3?zP^`@Flfymvql;6e)V`o%)jF3q3$Q!+y;kNm?A8D7KMN(XR@k^T8|aM|e}5UXB1YM6YywdXgeqz0VGZiG=!H??w07GhP(mQh@$<z?>MHo6-Ld0z5Qimv4>a-SxuYkZ&WKQ2Z`R2^62@u&@lWvTHDP1-ypq1!)&v8t`G!Ai^v8k|k8&c|zhrDJxxFg==VZ?eU*3ngkR$^_`%x;A$_mNgizmG!#6SiW)LR!^7&>hoL)-RTesx*$s+`I&21hk`PM}&pO!#;7)QKfIR`3(iQ*wz72#pYY<by?I~q~iY=T%4gSydsXNVG?WnO%l$&2<*(yEU+nYm+c0I-apkU8{NAP>K#sWO|itmd)FmG?+CTQ<+^5EJ5-hhddyT36Rng$ZP&ouMn$z?tO{skfgzF0KW8#8pym(%qeggZC(O)_wm+8dHEK=49oCj>0$HPCp{FpiGZ!s%5IhUz|3caOjA<z!JtG=p0fmN@(XUiozI&T^@cMG|O|#QTb3(JCO(?0s2@F7OhYEFE!`Y@kMEizHsp`Nfs4fh~-qc?H=iT&i%Do@v{l%mum#&_cnQMR(Gw`rGDr*{;#Yfu8znkE{r3Gj=ba*vi)w$Z<`<9s1N)PAOQuS>QWd*iOPGQ5vrkkK^LRy@6ODKnsIcrtpOtCeqxHIxR9e+p6ezdvl&E-g`Ys;2R;S1y}NO+7aTFHP<(y)KTNt1OhPamB%@X8#x6fm!AixkJfVD5Cx!+hAdZEiG<@A6rI}gd|j&S8ZlCy!T-=eH}miXY^X8Dbf+#i9|FxDRZQYJy_v++(+M9%=#uaM5B<NYl>'
DIGESTS = {
    'cross_zone/protocol.py': ('bfbabd49863d58d009baf45bd7ffa4b74c9b005637b77e2c3438986359f09039', '6c8d293d751b8339711b27bca92cdaff8b3dd98cc6cb4076a444f6c198c07d22'),
    'cross_zone/__init__.py': ('986b0a9190f3c132c29bfdbc7d9834b2d563e7bc952988e4487c85a848e13dfe', '5d5cfc6c8fe54de79a475d4f9ebc5bd824773bbf6b034f27afee5d68d23cd177'),
    'pyproject.toml': ('331962498e4ae5a243e088d38653e8c2ef9822789fbb14a2473c398b8d7227ea', '9b4491ba1138444cc3f69a537e567f45328ccc543bc95f795b6611f6ac0ea1d4'),
    '.codex-plugin/plugin.json': ('01f7ed47bd06bc57222c4326f371c9f9446f523fe82964a3c18a7a63dc7642c2', 'b57521b96ec35aff95b555e3549df779f49ad230f0c4702bef46b66e84873f2b'),
}


def digest(body):
    return hashlib.sha256(body.replace(b'\r\n', b'\n')).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；本任务无需额外参数')
    parser.parse_args()
    candidates = {p.resolve() for p in (Path.cwd(), *Path(__file__).resolve().parents)
                  if (p / 'cross_zone/protocol.py').is_file() and (p / '.codex-plugin/plugin.json').is_file()}
    if not candidates:
        known = Path('D:/code/ai/harness/plugins/cross-zone-development')
        if (known / 'cross_zone/protocol.py').is_file():
            candidates.add(known.resolve())
    assert len(candidates) == 1, 'Current Bridge installation could not be identified uniquely'
    root = candidates.pop()
    original = {name: (root / name).read_bytes() for name in DIGESTS}
    if all(digest(original[name]) == hashes[1] for name, hashes in DIGESTS.items()):
        print(json.dumps({'status': 'already_updated', 'version': '0.9.8', 'root': str(root), 'restart_required': True}))
        return
    for name, hashes in DIGESTS.items():
        assert digest(original[name]) == hashes[0], 'Existing file differs from verified 0.9.7: ' + name
    bundled = json.loads(zlib.decompress(base64.b85decode(PAYLOAD)).decode('utf-8'))
    assert set(bundled) == set(DIGESTS), 'Bundled file set mismatch'
    downloaded = {}
    for name, hashes in DIGESTS.items():
        body = bundled[name].encode('utf-8')
        assert len(body) <= 262144 and digest(body) == hashes[1], 'Bundled file hash mismatch: ' + name
        if name.endswith('.py'):
            compile(body, name, 'exec')
        downloaded[name] = body
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = root / '.state' / SESSION / 'bridge-upgrades' / stamp
    backup.mkdir(parents=True, exist_ok=False)
    for name, body in original.items():
        target = backup / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    changed = []
    try:
        for name, body in downloaded.items():
            target = root / name
            assert digest(target.read_bytes()) == DIGESTS[name][0], 'File changed during update: ' + name
            temp = target.with_name(target.name + '.cross-zone-update.tmp')
            with temp.open('xb') as stream:
                stream.write(body)
            os.replace(temp, target)
            changed.append(name)
        assert all(digest((root / name).read_bytes()) == hashes[1] for name, hashes in DIGESTS.items())
    except BaseException:
        for name in reversed(changed):
            (root / name).write_bytes(original[name])
        raise
    print(json.dumps({'status': 'updated', 'version': '0.9.8', 'commit': COMMIT, 'root': str(root),
                      'backup': str(backup), 'updated_files': changed, 'hashes_verified': True,
                      'source_transport': 'pinned_git_session_bundle', 'network_downloads': False,
                      'restart_required': True, 'processes_signalled': False, 'workloads_launched': False}))


if __name__ == '__main__':
    main()
