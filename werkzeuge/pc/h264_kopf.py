#!/usr/bin/env python3
# h264_kopf.py - liest die Slice-Koepfe eines H.264-Videos (Annex B, Baseline) und gibt je Slice
# Typ, ersten Makroblock, QP, Entblock-Werte und die Laenge des Kopfes in Bit aus.
# Dient als Sollwert fuer die Register-Mitschnitte des VSP (DECODER.md, 02.12.).
#
# Aufruf:  h264_kopf.py video.h264
# Grenzen: nur Baseline-Strukturen (keine B-Slices, keine gewichtete Vorhersage, nur POC-Typ 0 und 2).
import sys
class BR:
    def __init__(s,b): s.b=b; s.p=0
    def u(s,n):
        v=0
        for _ in range(n):
            v=(v<<1)|((s.b[s.p>>3]>>(7-(s.p&7)))&1); s.p+=1
        return v
    def ue(s):
        z=0
        while s.u(1)==0: z+=1
        return (1<<z)-1+s.u(z)
    def se(s):
        k=s.ue(); return (k+1)//2 if k&1 else -(k//2)
def nals(d):
    i=0; idx=[]
    while i+3<=len(d):
        if d[i]==0 and d[i+1]==0 and d[i+2]==1: idx.append(i+3); i+=3
        else: i+=1
    for k,a in enumerate(idx):
        e=idx[k+1]-3 if k+1<len(idx) else len(d)
        r=bytearray(); z=0
        for x in d[a:e]:
            if z>=2 and x==3: z=0; continue
            r.append(x); z=z+1 if x==0 else 0
        yield bytes(r)
sps={};pps={}
for n in nals(open(sys.argv[1],'rb').read()):
    t=n[0]&0x1f; ref=n[0]>>5; b=BR(n[1:])
    if t==7:
        b.u(24); b.ue(); sps['l2fn']=b.ue()+4; sps['poct']=b.ue()
        if sps['poct']==0: sps['l2poc']=b.ue()+4
    elif t==8:
        b.ue(); b.ue(); b.u(1); b.u(1); b.ue(); pps['nref']=b.ue()+1; b.ue(); b.u(1); b.u(2)
        pps['qp']=26+b.se(); b.se(); b.se(); pps['dfc']=b.u(1)
    elif t in (1,5):
        fm=b.ue(); st=b.ue()%5; b.ue(); b.u(sps['l2fn'])
        if t==5: b.ue()
        if sps['poct']==0: b.u(sps['l2poc'])
        if st==0:
            if b.u(1): b.ue()
            if b.u(1):
                while True:
                    m=b.ue()
                    if m==3: break
                    b.ue()
        if ref:
            if t==5: b.u(1); b.u(1)
            elif b.u(1):
                while True:
                    m=b.ue()
                    if m==0: break
                    if m in (1,3): b.ue()
                    if m==2: b.ue()
                    if m in (3,6): b.ue()
                    if m==4: b.ue()
        qp=pps['qp']+b.se(); s=f'Typ {t} first_mb {fm} QP {qp}'
        if pps['dfc']:
            di=b.ue(); s+=f' deblock_idc {di}'
            if di!=1: s+=f' alpha {2*b.se()} beta {2*b.se()}'
        s+=f' Kopf {b.p} Bit'
        print(s)
