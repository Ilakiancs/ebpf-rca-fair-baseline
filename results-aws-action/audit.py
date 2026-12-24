#!/usr/bin/env python3
"""Simulations behind results-aws-action/AUDIT.md. Uses the culprit pilot's runs and the registered run order, no study data.
Rerun from the repository's root: python3 results-aws-action/audit.py   (about 15 s)"""
import atexit, glob, json, math, os, random, sys
from multiprocessing import Pool
from statistics import mean, stdev
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(ROOT)
sys.path[:0]=[os.path.join(ROOT,x) for x in("scripts","analysis")]
sys.path.insert(0,os.path.join(ROOT,"results-aws-action","history"))
import action_draft2 as action  # the analysis as of draft 2
import run_action as ra

# ---- the pilot's one-CPU runs with two busy pods: what each score named, and what freezing each pod removed
class R(action.Run):
    def __init__(s,d):
        action.pilot.Run.__init__(s,d); s.pod={"burst":s.label["culprit"],"short":s.label["innocent"]}; s.role={p:r for r,p in s.pod.items()}
def pilot_rows():
    groups=[("D reg","results-aws-culprit/2026*_D_*"),("r1 off200","results-aws-culprit/trial/round1-off200/*"),("r1 off300","results-aws-culprit/trial/round1-off300/*"),("r1 off400","results-aws-culprit/trial/round1-off400/*"),
    ("r2 off50","results-aws-culprit/trial/round2-off50/*"),("r2 off100","results-aws-culprit/trial/round2-off100/*"),("r2 off200","results-aws-culprit/trial/round2-off200/*"),("one-cpu D","results-aws-culprit/trial/one-cpu/*_D_*"),
    ("C reg","results-aws-culprit/2026*_C_*")]
    rows=[]
    for g,pat in groups:
        for d in sorted(glob.glob(pat)):
            r=R(d); ans=r.answers(); P={p["phase"]:p for p in r.label["phases"]}
            sc=r.diagnose(); sh=r.share(r.label["t_inject"],r.label["t_diag_end"])
            rec={"g":g,"v":r.label["victim"]}
            for s in action.SCORES: rec[s]=r.role.get(ans[s],"nobody" if ans[s]==action.NOBODY else "other")
            for k,f in (("p99","p99_ms"),("mean","mean_ms")):
                for role,ph in (("burst","freeze_culprit"),("short","freeze_innocent")): rec[f"{role}_{k}"]=1-P[ph][f]/P["freeze_none"][f]
            rec["sh"]=(sh[r.pod["burst"]],sh[r.pod["short"]]); n3=sc["N3"][2]; rec["n3"]=(n3[r.pod["burst"]],n3[r.pod["short"]])
            rows.append(rec)
    return rows
CACHE=os.path.join(os.environ.get("TMPDIR","/tmp"),f"audit_action_{os.getpid()}.json")
if "AUDIT_ROWS" not in os.environ:  # worker processes read the cache of the first one
    rows=pilot_rows(); json.dump(rows,open(CACHE,"w")); os.environ["AUDIT_ROWS"]=CACHE; atexit.register(os.unlink,CACHE)
R_=json.load(open(os.environ["AUDIT_ROWS"]))

# ---- 1. false positives of the H3 test when the true loss equals the margin
T7=1.894579
def cp_upper(k,n,a=.05):
    if k>=n: return 1.
    lo,hi=k/n,1.
    for _ in range(40):
        p=(lo+hi)/2; c=sum(math.comb(n,i)*p**i*(1-p)**(n-i) for i in range(k+1)); lo,hi=(p,hi) if c>a else (lo,p)
    return hi
U=[cp_upper(k,72) for k in range(73)]
def one(a):
    kind,L,q,N,seed=a; r=random.Random(seed); t=z=guard=ev=0
    for _ in range(N):
        vict=[]; k=0; big=0; prod=1.
        bad=[r.random()<q for _ in range(8)]
        for v in range(8):
            cells=[]
            for s in range(8):
                x=[]
                for _ in range(2 if s==0 else 1):
                    dis = bad[v] if kind=="victim" else r.random()<q
                    d=-L+r.gauss(0,.05) if dis else 0.; k+=dis; x.append(d); prod*=max(1.05+max(d,-1),0)
                cells.append(sum(x)/len(x))
            vict.append(sum(cells)/8)
        m=mean(vict); sd=stdev(vict)
        ok = m>-.05 if sd<1e-12 else (m+.05)/(sd/math.sqrt(8))>T7
        t+=ok; z+= sd<1e-12; guard+= ok and U[k]*(L+.05)<.05; ev+= prod>20
    return kind,L,q,t/N,z/N,guard/N,ev/N

# ---- 2. the registered chain, and H1 alone under several effects
T={8:1.8946,12:1.7959,16:1.7531}
def tpos(x,above=0,c=None):
    s=stdev(x); m=mean(x)
    return m>above if s<1e-12 else (m-above)/(s/math.sqrt(len(x)))>(c or T[len(x)])
G={}
for r in R_: G.setdefault((r["g"],r["v"]),[]).append(r)
VV=sorted({r["v"] for r in R_})
def cell(rng,setting,v,mode):
    b,s,u=setting
    grp={(15,32):["D reg"],(15,20):["r1 off400"],(35,32):["r2 off50"],(35,20):["r2 off100","r2 off200"]}[b,u]
    r=dict(rng.choice(G[rng.choice(grp),v])); r["share"]="burst" if (b,u)==(15,20) else "short"
    if s==1000 and mode=="B": r["slices"]="short"      # 1 ms slices: share x slice of the short pod is larger
    return r
S=[(b,s,u) for b in(15,35) for s in(200,1000) for u in(32,20)]
g=lambda r,s,k:r.get(f"{r[s]}_{k}",0.)
def chain_registered(a):
    mode,scale,N,seed=a; rng=random.Random(seed); c=dict.fromkeys(["H1","H2 vs slices","H2 vs share","H2","H3 avg","H3 p99","H3 mean","chain H2","chain H3","H1&H3 split"],0); est={"p99 slices-share":0,"mean share-slices":0,"p99 slices-E2":0,"mean share-E1":0}
    for _ in range(N):
        out={k:[] for k in("h1p","h1m","a","b","c","d")}
        for _ in range(8):
            v=rng.choice(VV); cells=[]; h=[]
            for s in S:
                rr=[cell(rng,s,v,mode) for _ in range(2 if s==(15,200,32) else 1)]
                if len(rr)==2: h=rr
                cells.append([mean(g(r,x,k)-g(r,y,k) for r in rr) for x,y,k in(("slices","share","p99"),("share","slices","mean"),("slices","E2","p99"),("share","E1","mean"))])
            lp=mean(-math.log((1-r["burst_p99"])/(1-r["short_p99"])) for r in h); lm=mean(math.log((1-r["burst_mean"])/(1-r["short_mean"])) for r in h)
            out["h1p"].append(scale*lp); out["h1m"].append(scale*lm)
            for i,k in enumerate("abcd"): out[k].append(mean(x[i] for x in cells))
        h1=tpos(out["h1p"]) and tpos(out["h1m"]); h2a=tpos(out["b"]); h2b=tpos(out["a"]); h2=h2a and h2b
        h3=tpos([(x+y)/2 for x,y in zip(out["c"],out["d"])],-.05); hp=tpos(out["c"],-.05); hm=tpos(out["d"],-.05)
        for k,x in zip(c,[h1,h2a,h2b,h2,h3,hp,hm,h1 and h2,h1 and h2 and h3,h1 and hp and hm]): c[k]+=x
        for k,z in zip(est,"abcd"): est[k]+=mean(out[z])
    return a,{k:round(x/N,3) for k,x in c.items()},{k:round(100*x/N,1) for k,x in est.items()}
def h1(a):
    name,kp,km,n,rep,sp,sm,N,seed,dist=a; rng=random.Random(seed); c=[0,0,0]
    def e(): return rng.gauss(0,1) if dist=="normal" else (rng.expovariate(1)-1)
    for _ in range(N):
        # victim effect (sd between victims from pilot, not shrunk) + 3-block noise
        P=[.361*kp+.186*e()+rng.gauss(0,sp*math.sqrt(2/3/rep)) for _ in range(n)]; M=[.146*km+.087*e()+rng.gauss(0,sm*math.sqrt(2/3/rep)) for _ in range(n)]
        p,m=tpos(P),tpos(M); c[0]+=p; c[1]+=m; c[2]+=p and m
    return name,n,rep,dist,[round(x/N,3) for x in c]

# ---- 3. margins, bad pairs and test order
Tc={.05:1.8946,.025:2.3646}
def lower(x,a): return mean(x)-Tc[a]*stdev(x)/math.sqrt(len(x))
def chain_options(a):
    mode,N,seed=a; rng=random.Random(seed); C={}
    def add(k,v): C[k]=C.get(k,0)+v
    for _ in range(N):
        D={}; H=[[],[]]
        for _ in range(8):
            v=rng.choice(VV); cc={}
            for s in S:
                rr=[cell(rng,s,v,mode) for _ in range(2 if s==(15,200,32) else 1)]
                if len(rr)==2:
                    H[0].append(mean(-math.log((1-r["burst_p99"])/(1-r["short_p99"])) for r in rr)); H[1].append(mean(math.log((1-r["burst_mean"])/(1-r["short_mean"])) for r in rr))
                f=lambda x,k:mean(g(r,x,k)-g(r,"E2" if k=="p99" else "E1",k) for r in rr)
                for x in("slices","share"):
                    for k in("p99","mean"): cc.setdefault((x,k),[]).append(f(x,k))
                w=lambda k:mean(min(r[f"burst_{k}"],r[f"short_{k}"])-g(r,"E2" if k=="p99" else "E1",k) for r in rr)
                for k in("p99","mean"): cc.setdefault(("worst",k),[]).append(w(k))
                cc.setdefault("h2b",[]).append(mean(g(r,"slices","p99")-g(r,"share","p99") for r in rr)); cc.setdefault("h2a",[]).append(mean(g(r,"share","mean")-g(r,"slices","mean") for r in rr))
            for k,x in cc.items(): D.setdefault(k,[]).append(mean(x))
        h1=all(lower(x,.05)>0 for x in H)
        for m in(.02,.05,.1):
            add(f"split H3 at {m*100:.0f} pts",all(lower(D[k],.05)>-m for k in(("slices","p99"),("share","mean"))))
        for nm,x,y in(("matched","slices","share"),("slices for both","slices","slices"),("share for both","share","share"),("always the worse pod","worst","worst")):
            avg=[(p+q)/2 for p,q in zip(D[x,"p99"],D[y,"mean"])]
            add(f"H3 averaged passes: {nm}",lower(avg,.05)>-.05); add(f"H3 split passes:    {nm}",lower(D[x,"p99"],.05)>-.05 and lower(D[y,"mean"],.05)>-.05)
            add(f"  mean loss p99/mean {nm} p99",100*mean(D[x,"p99"])); add(f"  mean loss p99/mean {nm} mean",100*mean(D[y,"mean"]))
        h2=lambda a:lower(D["h2a"],a)>0 and lower(D["h2b"],a)>0
        h3=lambda a:lower(D["slices","p99"],a)>-.05 and lower(D["share","mean"],a)>-.05
        a2,a3=h2(.025),h3(.025); r2=a2 or(a3 and h2(.05)); r3=a3 or(a2 and h3(.05))
        add("H1 then Holm: H2",h1 and r2); add("H1 then Holm: H3",h1 and r3)
    return mode,{k:round(v/N,3) for k,v in C.items()}

# ---- 4. drift
def order(v,rep):
    r=random.Random(f"20261223/{ra.MAIN}/{v}/{rep}"); r.sample(ra.rc.BURSTABLE,2); return [r.sample(ra.ACTIONS,5) for _ in range(3)]
def bias(blocks,f): 
    o=[]
    for b,x in enumerate(blocks): o.append(f(5*b+x.index("freeze_short"))-f(5*b+x.index("freeze_burst")))
    return mean(o)
lin=lambda k:-0.056*k                      # payment p99: -0.56 in log over 10 positions
spike=lambda k:0.94 if k==0 else 0.        # ad: freeze_both mean 2.5x too high in the first 24 s after the diagnosis window

def main():
    print("0. PILOT, gap between the pods and what the scores named")
    for g in dict.fromkeys(r["g"] for r in R_):
        x=[r for r in R_ if r["g"]==g]
        print(f"  {g:10s} n {len(x):2d}  burst minus short, points: p99 {100*mean(r['burst_p99']-r['short_p99'] for r in x):+6.1f}  mean {100*mean(r['burst_mean']-r['short_mean'] for r in x):+6.1f}   named burst: "+", ".join(f"{s} {sum(r[s]=='burst' for r in x)}" for s in("share","slices","E1","E2")))
    with Pool(8) as p:
        print("\n1. H3 T-TEST: kind, loss per disagreement, rate | passes, zero variance, passes with the agreement rule")
        J=[(k,L,.05/L,20000,i) for i,(k,L) in enumerate([(k,L) for k in("run","victim") for L in(.1,.2,.3,.5,.8)])]+[("run",.2,q,8000,50+i) for i,q in enumerate((0,.03,.06,.1))]
        for k,L,q,a,b,c,_ in p.imap(one,J): print(f"  {k:6s} {L:.1f} {q:.3f} true loss {100*q*L:.1f} pts | {a:.3f} {b:.3f} {c:.3f}")
        print("\n2a. REGISTERED CHAIN (A: 1 ms slices behave like 0.2 ms; B: slices then names the short pod)")
        for r in p.imap(chain_registered,[("A",1,4000,0),("B",1,4000,1)]): print("  ",r[0][0],r[1],r[2])
        print("\n2b. H1: effect, victims, runs each, noise | P(p99 part), P(mean part), P(both)")
        J=[(n,a,b,8,2,.119,.074,20000,i,"normal") for i,(n,a,b) in enumerate((("100%",1,1),("75%",.75,.75),("50%",.5,.5),("25%",.25,.25),("null",0,0),("p99 null",0,3),("mean null",3,0)))]
        J+=[("50%",.5,.5,n,k,.119,.074,20000,70+i,"normal") for i,(n,k) in enumerate(((8,1),(8,4),(8,8),(12,2),(16,2)))]
        for r in p.imap(h1,J): print("  ",*r)
        print("\n3. MARGINS, BAD PAIRS, ORDER")
        o=p.map(chain_options,[(m,2000,i) for m in "AB" for i in range(4)])
        for k in o[0][1]: print(f"  {k:52s} A {mean(x[1][k] for x in o if x[0]=='A'):7.3f}   B {mean(x[1][k] for x in o if x[0]=='B'):7.3f}")
    print("\n4. DRIFT: bias in H1's log ratio if every victim drifted like payment (p99) or spiked like ad (mean)")
    for nm,f in(("payment-like",lin),("ad-like",spike)):
        reg=[mean(bias(order(v,k),f) for k in(1,2)) for v in ra.VICTIMS]
        mir=[mean([bias(order(v,1),f),bias([b[::-1] for b in order(v,1)][::-1],f)]) for v in ra.VICTIMS]
        print(f"  {nm:13s} registered order: mean {mean(reg):+.3f}, by victim {min(reg):+.3f} to {max(reg):+.3f} | run 2 mirrored: mean {mean(mir):+.3f}, {min(mir):+.3f} to {max(mir):+.3f}")
if __name__=="__main__": main()
