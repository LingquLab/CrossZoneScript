"""核对并备份当前 Bridge，更新固定版本的 Windows 指令解析代码；不重启进程或运行 NPU。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import base64
import zlib

COMMIT = '2515d3d04087cc0b0d4369ab9583483f4e641393'
SESSION = '8da52234-c88f-451d-95a1-fa33a978690b'
PAYLOAD = 'c-pNz4R_kcvVTRFo^wGdU}8H?;+FKd4sCs}W9MP#_MHM(719E#g+wLck0$=_Z$5UVT}fcvyyP5=q}kco`JUMopBr8hr>XN-9ErVE5@)d&huzgf<JfA9>Hk%h1YTxki5sP>ILRy#-HI??iS#?mP17LF+$ghPXez8AwIXpV63eyHg$P5-i<e6`^1F;`9F3!3Nk|rMx(I`5e*H%p7Y`GWe+4LUpI@!lfsaULNxZbWmb~jYFl8FVk>jXGsh0$+EL9MvCm&CKJUc(TJ{w%Mty?z?d^Zz7e*WFz5s3Wb@bdcd^zz*5TVv)<hq!ZlfGhZLGW_>oNY74(mseNLZ<iN?F^q#}XYb*DBD%2ZRS=3+GH#4cI={J{zj~dwlj5t>?My!R+OOX}j>o@^8}>LF4*qj?b#{4C9S`7cXEynK*n4dKaGYQ6A3oYYsL}ZUYH;!1`FL{u3!)e|5SHhg9Pimb=yUINCf_2pG~)E~!-tcLGTk$M;hj`OzV$hu;F0G1WiTAPzdUt@ga7$7xVknGj3W#FAsV2=bF+~(9%qwp-|^oUtsg#qzjCw1I}NG*r95NDmczdP9tZrnjx+IY)Etk;jfstSGI#z?F3i!nJ9&YR`!vADl>)gxpItjYo?QLnoSvMY*AhE!{8P@?MC9TgCi^eUmVj_4-|qb!WP7lfX%Kx`r^z1twfCl=#N%-nK<%a+i_=MTh$UWSpqKAD-j`13**bpKw|6L~|28LInoawK-5fXCNZHxX7nj4q>B-fAXvhD)m{|_8MI=&HThg}dW1dl(*!tChaN*N?^$I>`y&m47@801)eEKu^eEnLyk`{`Od+_+p8xKBbvz`Zc4qyA@^`Q`l@Hu;RfZsj3<HDWS!heh3_W}Os%>lw6_%Fxnx4j;GzL^SuJo0>a`qq8p;T;d|AM|?r$_pU5!3?}b5TW<*gj!463c;VK6-lsAMEP2+fAp;bD^9E^&MY?!TN;l0wv}dyZO!2Ey%j`Oi9zaLBC>T7Sr?#a#RHI`x6a&YDB2ba4X_cPL0KfC0y=V+0`3=sx`|kYE)aq0Ic~PC=3dk8Cg~~+vKD-ATQBWV=jEgu#&;rV*~S718_?TouJ9?z1(gcXtnShUeYY*3K$51gSpB}$>`3aGrDZPN%v%7FhURx?>oBAzEnb~n%Nv3iH5sHi$yYaSG)YI{FE|0Doo5jtIDeC&#=6i@a5emiSCus}V8=rMu$ATpsVO(TQJ6R{=tiAxp>`Z^AFARN3{A51F31)j(S||HH`XsFAJ5Qkyxx)ZYY_SIU23_>{1)!LK6-OVw!xohh|^cE;r?|02=5%A2_AUxdGzWvn&y7*2tW6y@Y#FiTK~F&AOJQqJMs|z@GV+nPXPS>%)`%@J<~qPu5#jh;l<!0K<pS$yNK;Q-_mt1OCCzx)zu$;Z(m{RChncX-*Y20hvwEIR&L^EaniP?vHwt*%?J=4gXRPKgH_A!0$3K{m{!wjmXJy5<+#w)rGAi9Nk>kl!nZZ$r|+9|XQS2QKS?b9$!RnpSm(Ad2FF$xf_LTGCE8ud68D|}$MYXIT#G@H#K|rmOx`R7iP2`qHjyMh<tR+CE1Rzx(r!*;o2h}Pgt$s!)gm8?SNPr5Sy$EG`lVCq*ku>2)?j}HljV&(7^tu;XHA4Ba9YTJqdbJkG2@2HGky4OeQV8vXfBdf5=3f11z)_*R_iR)-Iovd6y~a*<L8^)+-SnLBs!4yhIFDVAWZ6!37b)VlY2o(lB^$5dh7`$$>=K&-+0zSB*Kq9ynKE5nlhCcxVqj96NbYBbe3ZO$T}UK|D^l1f?}mITCm0J3{?gHNYdq`efi}HXjrJ82-oO+&B7V;1P9AWG%e-|!RDZdJmT?U8DuE`z7=HPj&tIc@vTT9@e1z2QmBxyrP8WPN$Cp21!@BbK0iv7_bcHsP9=*lh(xO9DEPJWB$zxQ4s^AIOI!UyxExzbxxdCU9AYLnJm|RA=PIJrzipH22_b?&>cgl<;|3H0P!rSu(_D#gZ>o>T-@7YhYME+cEeLP3yDk%6bxDK+4O@lcFn0Y^al89R97G&8z$;Jx04X{vH%L-v5yv-uXB`E9u7$%->{=$2jGyLeTRxQP_6A05pq*kk`5GYgE=WY~kjw;uyk)C!mu+hZk%j7Ry0&*`7uJ53CO^Ce0ahX?!C_AU)>?8w6{twr$MaV&2aXWY1n6RJRN=fh%7SQJ${%JRHe_8S?!lL{k++Fldlw~<VFTS&T^y;E!lx*}yrV8^ZCNU?O48a_v(_oC^eM_Vm>Kpi+^De`DQPq?>4jE_U@ufI_w(GKEZRPg$5fE6Wg@s)+#A-PE4dumUB#;wVzi$jP`wWL3AzVB2}WruWI{1_y$6g4KpsmoCAV*73xUCF6$<D&ss35l@RK|%l(!r{pmyY(k&4|aB?!q28ex4bW6trUK8ev;u~EQzJXC>Z!_4&tS(-^+s>wLJ@j_@AS|4SXk<?dnD9VAX0I0}@JU5C#-QBQti;$(nid?I|UanGpj7fUBPK4v8UJ&$uazP~_BZ3~Fb0Z$o{&j*dd3llcK@r=WoE~!!RP*W?THVaDf!R$L?*6NzR+-GMh^REM?e0R{`@vkKSxZBocTSxQSe&+&B2C@7Fq=6aC^N@$vzc0_fbM?pG<4T~p+jjKeL}b<d1Y}NvL>bhR3-}-qC;2jxu{W~+;YC|Twn@-whZ1zPtVKoMGloA26ZFXW5$uhp}?lVKd?0ls1e<^G?Zq<CW?vXX;LIaHQ1G=fOOlXq>;cSdc3&>H$Hw6F${B~2ZAN6H{5f&q4IRx2+}LXe%35dHXz^{r1L2iXTE;ZL76%0R5;MsZrIx=%_kf;QV%%hD3+_z7)=s!FY~FBIL`F>0DAKjgcK{>(mXo9^m@b7^ntX_t7^ml6KPbA=yJ>+h%O8cs54+1P*))l8u11UGP(oy8FmuLgu}9O;w^LOG7D&!>1?Z{Fg#MT3JpV$IszRVwaVCOl0&M=zY<A8iE^?ftl%A)$~)kiVWDMsASPR<`3Mzid}a9C<`VZo<{$^<@Sgp23{lNEvr;wCsxrA@x68C*;Zsx`CDAr<?M-fNl3bgnSoP;n<Sd<hv3dg(pXlNw(B^hgB8VnPyfkJ6-ZW+FX+TXC$b6f%{4IvEVC3L}QUpS*tpYL^12j97wm|IJh<~Jwn0%ew3L;cD4P;i_bm#K~G8>><j%aQW-QTcE8HQ>j1&$eMAd^YS0cl8cAX{z%<i+>XbSgvNN@yOh4N_$tTSrJ6s`OHu-&8joTVJr%2yPn2-c737l=YFa>Y;g5r6Z)z!61{TFwnLPF$gzZN_n~lu7`tZts91HN3vQUr$Fhclwq|uFvU>9Boz-gt;{U7M+*6*jL9}LR&LnH4L73>Z&8I_q=7PIsAdeM0OEnRm)F$7Ab4{x3jpv54=xk#2B5QMb_@y28rn1-?oeZ{i&?B8aK<!(+gQ2M)W&jTu*;VO%@E(ADj(TVY9`_>wYi4hjovJm7#OdA|NVE`uIIkdwjC8|AB4*&|75+=HTvzcXRgm$nvC@dVZeha2zUfQX8NEt^{GB8;W_T`&3vfT0kcHcYYcARu+8q+u-Tzyf+r9FOrNt>34)0F$D{(t20G*b1GRD`PM`w^%>yI=_g0YSP#o~IDR?Eg*~e1AEHQ?>MmVn__Xtuqg3Xz~psASSqDGc=w-BgKuuP~^&)%n4nW3Ug1u2zLXuu7ilv=P!i)fHM@kQnaAv&_p#hT0OJBB+0RjQCAm+O=!A}HP?L*ZM@b}0}vF06Ojb(m*?2>q0C4`C5t0lvjIVed{@%K$jUHSZcK$Q2$NF(E*6Q><9f&a(wXXzA)HkZ+nc3zmYi9h_HQK;Io)H(*t(a;;UI0@H8NYh(h-&Q0iq$~#QNmD^u21&oVW?2P*~zor<PV2PP91Fbj;A1rlfs7;LE7$F5kEi9;PHqE7m@=WR~C)zlBgKkr9kFvNoA@zYWjsEMhs8n+0dT5>?V?a#u%m)^jA9G*7ilbDJ+BS5m)mb5QiyY@j!3O^toL&#!8x$6lDz-2%Bv&Hpu>E#ubEwo>Xi4jZC+M+y1Vi4tzR55;KI~2ECq_$@xjs())8+8P$+a^W4ljqYC?mtgr~IuJ4I426Npq&?EeF8!vq*|x+VC;&c`<;tE$Hx^*!iQi0pIP%dPmG&r(X_VhNCr{X6<NWtKTT%2%?&ep{<h(0Of`qe!;bDOBW$?jmA60T}WXtopIBf94NoA%NYwN41Gl?ag%1PHbga|WxtEET{OBgeecTXSee-otMZ7~Q%V}-EL584)PQxtev->p#q|le5t>$ljSP^9_0H;5@-jJd39`QdMLCV3!9~D>ra}7bBu2GKx1=m;)23F_w(q-8Q|z{=G73jQ^`G(;J4btMyiBLust+nWPunW%rJ;WsZ>5pl1hlKFlPq)fO{>Kb)eYvYizs8{NwE~T{5ZHUs;O_RpUD@-NiYv0+ANo<@g3yqU?LP4xG<)GA7ot~VnGKjh2sq(VjF~0CcDz7g^S#sz**OFhH`y!^>6fe!25aZO1^swfu#uZ+KjxwWFtBa{&#RH$LG;nifmKxE~7ZPxcYT4lt_pzI7o>XPUpgzu=1GGlZ(^AIgUv|zP1W$+_ntz-F}(o^a)Dec;XWyZU~9xZ9qYY)K6W(bSP8(26{+|j%sk4w?_JsA^N@qvi(b6js7Q2RAmXO$vJPd5Fq-ZJd{sie<zqnF(h~9?#j3k3Fu$A-i=OS<q(vl;Ij_?SaHJS9*IjM9dMHOZKlv`tn<BF6|q2Mmq>R5V!yb1lJ>q@11>=u_QV=A$gf<4hRN0q8>KCehI?+31YoUbMqTR?Q%D{H^2=?(LT*5bfd<BB%fHjn-3YO=FiQ^u7{w+mfw3}~<vmUdP7u-F2=#V^DyAvP)0wRMKy3|eZrIve6h--f$F2LIwaQ%@iewO&JaA*F<RiuCLB9V>F5ik_?(C3NC8QnrkcLFN7aJl-=}c~26dVzniA+gk1U9k~9n9XT`=N*?5^^>f%B$xLdgoM8@Y4ET#<+6k0ry|_;NQ-y)03c_n6mTZ1OoM~Rm&wEzQio`7C?n%#u$6|;9HE^?1G8Z+C@A$4ed;*fex&|$t&l|jDYmB3Zw0O^2g(nujAml8y^|A#6uD{c6UlpHr_u1X+KZ#c(mrr*l0^>Q;`UaCR>}n45<34K(aR2T(q$k2B9VFKXU;JyKSCcSHa#kiyii%cy^wK9oL@DEw4vQe-S0!ql^~>o~I|Cp7F>-0fzXWv7EZ2B6Wm~c>ZlJ$$%pe;|{Wd*!A}a)%}*i{jTf#rMW9B!ae5NRo!e-dG%N-O0Q?^OV^9Qw*ThRWUt<AZ|A;+4V}%`aMzWLuHv*eL*lZYss4GNY!jiCJe1m$YxeV25jnP`>67~GN+Bt)FGr56c{cNFT7Y)lS^f>w*HK$`uL^eaal#!*tg}<9Fcbi73Sp`WZ%@>F1A4EbU#w}QfG4$Q0m}x1u$s3utOcKurM%pKQ-5YqZnxGLB8)9;P$ILT>2Zig2e(wC4x5(AoXima^5w0)bvkNJ0@SEC*?5$5M-^dKRgSi95(Bn|;m8wgQ77ys<l8p2lA(09kcu&OlArq+H|QlfKIf6Y-6XFcvIQy0SFX~Sx`wy;dt5rbYH5>QPS>h8Ky<Gwv6{l>n_syeMcQshlIxF^%D$rhZmTBmx?`WEw;`%qQ%^00_ImC;TW(KjEw#|_xOpGr>58J%=XkodC=YmEurS8jyO5{4E>9()Ib5EGK8r9l+%^waBJ!dmTAbZ(TQAzwz{D-RzEQ#kv-|-C=bGjpOKCW``gDG6c4%a46r)1rcrsAnLcz^jdwEWK3<+_&X6Jz&fa14)uh?9mJN4=}Zot+(6u-;Z4`#BUhlC`hjON&q$3APJAY#HP7fHs&<+U^Xbg^ZgyEwVYpv5SWX!sw^%$c_SB@@sSD1LPDAWd3%_si%xz*yqC98+U+z6fP3$DRI7r!{n8>Or_Zkk{n~D7~9w>z0=UXBqOMqy(szg%sTCM}i+Ky>)Z%9d>$(v$Cv2a$}3P;wx%e-PP9){YrJ;<<KwqAAs%eYdXt^5iE7)Iv2`F*}`N)+1l3JSX*neK61~q*a+9yASe5_$`4vrl?QU1q^-)f!t(XTx3Rl_0z33;&<tWGzEG3$Zl~aPSRsGKUryj`G!-GgOf-EU2tZ0_q)Qw7MAJ^YpxobYZ`klent8huf7GFiABQd4$1K?*I1_i}P6K#Z3EGC_QeK$9=K#SRj)QdRyqS6-w0rxKyfVCb$G;7M1GOKD05t{D^dG-)Adi3pb&m1l7tE%79~xdJ3jDdye$GNeNxuov>%Q&2<wu{c21DoM=fMU3I0F0>!YQKp4Y2%3NcKJ(<TRL|)dMh=wzso*86qL0={gAgPWk}eZ3(6?H{a3GVj2SiS<%7ocm1O`l+G~x6k5sr!m19`rH9T^;3;S%awMmNaq^{h<IN0T&=&5J&Y6uPNw2w5UvPe*9uUuPzh;jlZJnG+wvkiGUzi5k@JRa!o)o8-BR~x?DxIF6rHEFov%_g3p?=pt=)Qc(lj2(nu>Tz}Cnox0)X#swO-*+B(n#K2FAR?PG_nrG@1m4I@m>xK(;zFm8dF!mYdBtzcHyM~A0`bVJd!V1LIs`|Bp#Hq)YVnEhK;U0{?kR5fC8s|C)ikURg~H!k2V8p3Z6?vKGH<PkEPj%p*xLb6*?8!9g2x|*fjhkA(kN8I{60RPI4Q7KLMH25&!(W4Wu}05L3e2Q_=+$OE`xf{GaP{cbbRVabumxFu%yMReHR)H-|0S^%Q@XV^4!e@JBhv0wVW{&x<}WZg1fx=<jm!;Mf74fQgfbzcCm#4Fv8!)5s5J*ZBj8FOVVd!J?5`n5J{Sn6Bp_+_|=Hl7TDLUXz3df(J@FAz;C%fzFd2<I{<pIK2tNP@ZS%?(x-LP8L-}GdN{oh{F%yl~4EKB9{tzBnw@V^}eE5Gz&;HdtX+fD?G#|N+vFg4b-S?k;Lmczqr!Xu!V6nuOK^zLlv&nGvynkyTA|uT4=Fm(V4WW{<isDwp)yGpr`)YBQHYQjJp@mY~^DL6u71k4t?5JPAOTvTi`ofxSfQXL}|QEJkE>Z?S9Aw0`xF=WC~xXVIuVfNox_w#a2bf)0^{L@!qRJ7QPXZ8gQjJrvf1!S#y0YOC2|UO&|eNQF)T1xD!)Qa`9<+{%kGh1yKSDWyo@sl}I>^LD6Yjo{vkFLnCI&Gx%W=I+=$rU_*~FrZaW9`>@dMQO6{n)0;_5Jz4lT!jSy<fA<lL8v'
DIGESTS = {'cross_zone/protocol.py': ('6c8d293d751b8339711b27bca92cdaff8b3dd98cc6cb4076a444f6c198c07d22', '887c4025cf4964c9a2ef37f3e4723db30f74ccc5a1f48aea3886cb2ac72a89bb'), 'cross_zone/__init__.py': ('5d5cfc6c8fe54de79a475d4f9ebc5bd824773bbf6b034f27afee5d68d23cd177', '88c36eb4b218e41e96d44c63dfa0a1e95fbd5931eeb863adca2b901236fe5df8'), 'pyproject.toml': ('9b4491ba1138444cc3f69a537e567f45328ccc543bc95f795b6611f6ac0ea1d4', '6bf9a0c7805fd25f8fc3b6d11597be8d8df21665be97c54b7e689421e1e17102'), '.codex-plugin/plugin.json': ('b57521b96ec35aff95b555e3549df779f49ad230f0c4702bef46b66e84873f2b', '56efb220e6d0f1e8a97e01ae5be4dabe591490a114e8f05b5250e9fb71a2e501')}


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
        print(json.dumps({'status': 'already_updated', 'version': '0.9.9', 'root': str(root), 'restart_required': True}))
        return
    for name, hashes in DIGESTS.items():
        assert digest(original[name]) == hashes[0], 'Existing file differs from verified 0.9.8: ' + name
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
    print(json.dumps({'status': 'updated', 'version': '0.9.9', 'commit': COMMIT, 'root': str(root),
                      'backup': str(backup), 'updated_files': changed, 'hashes_verified': True,
                      'source_transport': 'pinned_git_session_bundle', 'network_downloads': False,
                      'restart_required': True, 'processes_signalled': False, 'workloads_launched': False}))


if __name__ == '__main__':
    main()
