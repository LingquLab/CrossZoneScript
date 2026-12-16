from pathlib import Path
import os,xml.etree.ElementTree as E
from html import escape
out=Path(r'D:\00_项目\03_MegaMoE\1216乱序测试') if os.name=='nt' else Path('/data/zyr/MegaMoe')
mx=E.Element('mxfile',host='app.diagrams.net')
add=E.SubElement
nav=[];pages=[]
ink='#152e48';blue='#1461b1';green='#00796c';orange='#ac500c';purple='#6940ad';gray='#50667b'
def box(x,y,w,h,t,c=ink,bg='#ffffff',size=17,bold=False):
    style=f'rounded=1;arcSize=14;strokeColor=none;fillColor={bg};fontSize={size};fontColor={c};fontStyle={int(bold)};align=center;verticalAlign=middle;fontFamily=Microsoft YaHei;'
    a=add(root,'mxCell',id=str(len(root)),parent='1',vertex='1',value=t,style=style)
    add(a,'mxGeometry',{'as':'geometry','x':str(x-w/2),'y':str(y-h/2),'width':str(w),'height':str(h)})
    svg.append(f'<rect x="{x-w/2}" y="{y-h/2}" width="{w}" height="{h}" rx="6" fill="{bg}"/><text x="{x}" y="{y+size*.34}" fill="{c}" font-size="{size}" font-weight="{700 if bold else 400}">{escape(t)}</text>')
def line(x,y,z,v,c,dash=False):
    style=f'endArrow={"none" if dash else "block"};strokeWidth={1 if dash else 2};strokeColor={c};dashed={int(dash)};'
    a=add(root,'mxCell',id=str(len(root)),parent='1',edge='1',style=style)
    g=add(a,'mxGeometry',{'as':'geometry','relative':'1'})
    for key,l,k in [('sourcePoint',x,y),('targetPoint',z,v)]:add(g,'mxPoint',{'as':key,'x':str(l),'y':str(k)})
    svg.append(f'<line x1="{x}" y1="{y}" x2="{z}" y2="{v}" stroke="{c}" stroke-width="2" stroke-dasharray="{"5 6" if dash else "none"}"/>')
    if not dash:
        p=z-10 if z>x else z+10
        svg.append(f'<path fill="{c}" d="M{z} {v} L{p} {v-5} L{p} {v+5}Z"/>')
def event(a,b,t,c=ink):
    global y
    u,v=X[a],X[b]
    box(35,y,38,26,f'{(y-174)//44+1:02}',gray,size=14)
    if a!=b:
        line(u,y,v,y,c)
        box((u+v)/2,y-13,min(abs(u-v)-8,650),23,t,c,size=16,bold=True)
    else:box(u,y,258,32,t,c,'#edf3f8',16,True)
    y+=44
titles=dict(A2='同核标量发布 · MTE3 → S',A3='同核标量发布 · PIPE_ALL',A4='同核 MTE3 发布 · 128 B',B2='异核发布 · 普通写',C1='异核发布 · 每核独立原子计数',FENCED='共享计数 · 显式事件同步',PROGRESS='共享计数 · MTE3 流水同步',DIRECT='每核直接发布 · 无计数器')
for r,modes in enumerate(['A2 A3 A4 B2 C1','C1 FAN1 FAN8 FAN16','FENCED PROGRESS DIRECT'],1):
 for m in modes.split():
    key=f'R{r}-{m}'
    page=add(mx,'diagram',name=key,id=key)
    model=add(page,'mxGraphModel',pageWidth='1440',pageHeight='940',grid='0',page='1')
    root=add(model,'root');add(root,'mxCell',id='0');add(root,'mxCell',id='1',parent='0')
    svg=['<svg viewBox="0 0 1440 940" xmlns="http://www.w3.org/2000/svg" text-anchor="middle">']
    inc=r==3; fan=m.startswith('FAN'); per=m in ('B2','C1')
    shared=fan or m in ('FENCED','PROGRESS')
    pub=shared or per
    b=16 if inc else int(m[3:]) if fan else 1
    n=32 if r==1 else 512
    title=titles.get(m,f'共享原子计数 · 每核每批 {b} 行')
    box(720,31,1416,50,f'{key}     {title}', '#ffffff',ink,24,True)
    topo='24 发 → 8 收，每个接收 Rank 对应 3 个来源' if inc else '16 对跨机 Rank，一对一'
    tag=['184543f8','6d8121fe','2d3a05a9'][r-1]
    box(720,79,1400,32,f'{topo}    /    每个发送 Rank 有 16 个发送核    /    每核 {n//b} 批 × {b} 行    /    本模式 {n*16*(24 if inc else 16):,} 行，0 错误，0 超时',gray)
    names=['发送核','本地进度区','发布核','接收端 GM','接收核'] if pub else ['发送核','接收端 GM','接收核']
    X=[196,470,744,1018,1292] if pub else [245,720,1195]
    gm,rx=len(X)-2,len(X)-1
    for x,name in zip(X,names):
        line(x,142,x,808,'#bdcddc',True)
        box(x,121,256,40,name,'#ffffff',ink if name!='接收端 GM' else blue,18,True)
    y=174
    if inc:
        event(rx,gm,'置 armed = 1，仅启动时',green)
        event(gm,0,'发送核轮询 armed，首次启动后连续发送',green)
    else:event(rx,0,'接收核初始化 ACK = 1，发送核逐批等待 ACK = e',green)
    event(0,0,('MTE2 → MTE3 · '+str(b)+' 行' if shared or inc else 'MTE2 预装 → PIPE_ALL'),blue)
    event(0,gm,f'MTE3 写 Payload · {b} × 7168 B / 核 · NOTALLOC_CLEAN',blue)
    sync='PIPE_ALL' if m in ('A3','A4') else 'DSB_DDR → PIPE_MTE3' if m=='PROGRESS' else 'MTE3 → S → DSB_DDR'
    if m=='DIRECT':event(0,0,'PIPE_MTE3',orange)
    event(0,0,sync,orange)
    if pub:
        if m!='PROGRESS':event(0,0,'S → MTE3',orange)
        event(0,1,'普通写 done = e' if m=='B2' else 'MTE3 Atomic Add +1',purple)
        target='16（每批独立）' if inc else '16 × e' if shared else 'e'
        event(1,2,'等待计数 = '+target,purple)
        event(2,2,'DSB_DDR',orange)
    event(2 if pub else 0,gm,('MTE3 写 Ready = e · 128 B' if m=='A4' else 'Scalar 写 Ready = e · 8 B'),purple)
    if pub or inc or m=='A4':box(X[0],y,252,30,'PIPE_ALL · 保护 UB 复用',gray,'#edf3f8',15)
    event(gm,rx,'Scalar 轮询 Ready = e',purple)
    event(rx,rx,'DSB_DDR → S → MTE2',orange)
    event(gm,rx,'首读 MTE2 · NOTALLOC_DROP',blue)
    event(rx,rx,'逐行存快照 → PIPE_ALL',blue)
    if not inc:event(rx,0,'本核完成快照后返回 ACK = e + 1，允许复用本核地址',green)
    else:box(X[0],y-92,258,32,'无批间 ACK · 下批换地址',green,'#e5f6f2',16,True)
    assert y-44<810
    unit='本来源 16 核共用一个 Ready' if shared else '每个发送核独立 Ready'
    order='批内从最后一行倒序读' if b>1 else '每批读取一行'
    tail='发送无需等待读取完成。' if inc else 'ACK 只约束本核下一批。'
    box(720,836,1416,40,f'{unit}    /    {order}    /    主机核对每行 14 个 512 B 块。{tail}',green,'#e5f6f2',17,True)
    box(720,882,1416,32,'时间向下，e 从 1 开始。箭头表示程序操作与依赖，远端写入何时可见是待验证问题。',gray)
    box(720,914,1416,26,f'MegaMoE   /   32P   /   mte32-{tag}   /   {"mte_incast" if inc else "mte_order"}.asc     •     {len(pages)+1:02} / 12',gray,size=15)
    nav.append(f'<a href="#{key}">{key}</a>')
    pages.append(f'<section id="{key}">'+''.join(svg)+'</svg></section>')
html='''<!doctype html><meta charset="utf-8"><title>MegaMoE 32P 时序图</title><style>body{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;background:#eef3f7;margin:0}nav{position:sticky;top:0;background:#152e48;text-align:center;padding:15px}a{color:white;text-decoration:none;display:inline-block;padding:6px;font-size:14px}a:hover{background:#1461b1}section{scroll-margin-top:108px;background:white;max-width:1440px;margin:20px auto}svg{display:block;width:100%}@page{size:landscape;margin:5mm}@media print{nav{display:none}section{break-after:page;margin:0}svg{height:95vh}}</style><nav>'''+''.join(nav)+'</nav>'+''.join(pages)
for ext,data in [('drawio',E.tostring(mx,encoding='utf-8')),('html',html.encode())]:
    path=out/('MegaMoE-32P-MTE.'+ext)
    if os.name!='nt' or not path.exists():path.write_bytes(data)
    assert path.read_bytes()==data
    print(ext,len(data))
assert len(mx)==len(pages)==12
