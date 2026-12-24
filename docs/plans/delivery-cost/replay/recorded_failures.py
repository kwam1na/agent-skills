"""WIP seed: list each check.failed in this machine's run-delivery archives, once per delivery and entry id."""
import json,glob,os,collections
root=os.path.expanduser('~/.local/share/run-delivery/archive/agent-skills')
seen=set()
for d in sorted(glob.glob(root+'/*')):
    for snap in sorted(glob.glob(d+'/2*/')):
        for j in glob.glob(snap+'**/journal.jsonl',recursive=True):
            if 'fixtures' in j: continue
            es=[json.loads(l) for l in open(j)]
            for e in es:
                key=(os.path.basename(d),e['id'])
                if e['kind']=='check.failed' and key not in seen:
                    seen.add(key)
                    print(j.replace(root,'')) if e['id']==0 else None
                    print(key,e.get('subject'),json.dumps({k:v for k,v in e.items() if k not in('id','kind','subject')})[:600])
print(len(seen), len({(k[0]) for k in seen}))
