import sys, json, time, numpy as np
sys.path.insert(0, r"C:/Users/user0/Documents/Projects/roast-command"); sys.path.insert(0,".")
import simx
from simx import make_cook
from roastcmd.backtest import replay
def scen(label, n=30, seed=100, oven=200, **ovr):
    simx.OVR.clear(); simx.OVR.update(ovr)
    errs=[]; tms=[]; late=[]; t0=time.time()
    for k in range(n):
        c=make_cook(seed+k, oven_sp_f=oven)
        if c.truth_pull is None: continue
        tms.append(c.info['truth_min'])
        rr=replay(c.roast,c.plan,c.events,c.readings,c.truth_pull)
        errs += [r.err for r in rr if r.frac>=0.5]
        late += [r.err for r in rr if r.frac>=0.75]
    e=np.array(errs); l=np.array(late)
    print(f"{label:34s} oven{oven} med cook {np.median(tms):4.0f}  2nd-half n={len(e)} bias {e.mean():+5.1f} MAE {np.abs(e).mean():4.1f} within10 {np.mean(np.abs(e)<=10)*100:5.1f}%  last-quarter bias {l.mean():+5.1f} w10 {np.mean(np.abs(l)<=10)*100:5.1f}%  ({time.time()-t0:.0f}s)", flush=True)
if __name__=="__main__":
    import ast
    label=sys.argv[1]; kw=ast.literal_eval(sys.argv[2]) if len(sys.argv)>2 else {}
    scen(label, **kw)
