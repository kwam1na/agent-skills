"""WIP seed: how many modules the caller rule in this checkout brings for each recent merged story: [count]."""
import importlib.util,json,sys,types,time,subprocess,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
sys.dont_write_bytecode=True
spec=importlib.util.spec_from_file_location('rd',ROOT/'skills/run-delivery/scripts/run_delivery.py');rd=importlib.util.module_from_spec(spec);spec.loader.exec_module(rd)
g=lambda *a:subprocess.run(['git',*a],cwd=ROOT,capture_output=True,text=True).stdout
allc=[l.split(' ',2) for l in g('log','--no-merges','--format=%H %P %s','HEAD').splitlines()]
n=0
for h,p,s in allc:
    m=re.match(r'(V26-\d+): .*\(#\d+\)$',s)
    if not m: continue
    files=g('diff','--name-only',p,h).split()
    py=[f for f in files if f.endswith('.py') and not f.startswith('tests/') and '/tests/' not in f and not f.startswith('.agent-skills')]
    if not py: continue
    t=time.time()
    try: found,over=rd.caller_modules(None,p,h,ROOT)
    except Exception as e: print(m[1],'ERR',e); continue
    ch={'tests.'+Path(f).stem for f in files if re.fullmatch(r'tests/test_\w+\.py',f)}
    print(m[1],h[:8],len(found),'notchanged',len(set(found)-ch),'over',len(over),[Path(x).name for x in py][:6],round(time.time()-t,1),flush=True)
    n+=1
    if n>=int(sys.argv[1] if len(sys.argv)>1 else 110): break
