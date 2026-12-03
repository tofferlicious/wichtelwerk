"""The safe preview must reject impossible rosters like the real flow solver."""
import json
from datetime import date, timedelta
from pathlib import Path
import random
import subprocess
from flex import balanced_assignment

ROOT = Path(__file__).resolve().parents[1]


def test_demo_validation_matches_real_solver_and_finishes_hard_cases():
    rng = random.Random(971)
    specifications = [(2, 0, {}), (0, 2, {}),
                      (5, 6, {g:set(range(6))-{g} for g in range(5)}),
                      (50, 50, {g:set(range(50)) for g in range(50)}),
                      (10, 20, {g:set(range(11)) if g<5 else set(range(11,20)) for g in range(10)})]
    for _ in range(48):
        g, r = rng.randrange(1,4), rng.randrange(1,5)
        specifications.append((g, r, {a:{b for b in range(r) if rng.random()<0.6} for a in range(g)}))
    cases=[]
    for g, r, allowed in specifications:
        people=[{'name':f'G{i}', 'email':'owner@example.invalid' if i==0 else f'g{i}@example.invalid',
                 'gives':True,'receives':False,'managers':[]} for i in range(g)]
        people += [{'name':f'R{i}','email':f'r{i}@example.invalid','gives':False,
                    'receives':True,'managers':[]} for i in range(r)]
        cases.append({'body':{'title':'Solver test','date':(date.today()+timedelta(days=30)).isoformat(),
                             'retention':24,'people':people,
                             'exclusions':[[a,g+b] for a in range(g) for b in range(r) if b not in allowed.get(a,set())]},
                      'possible':balanced_assignment(range(g),range(r),allowed) is not None,
                      'low':r//g if g else 0,'high':(r+g-1)//g if g else 0,
                      'allowed':sorted(allowed.get(0,set()))})
    script=r'''
const fs=require('node:fs'),vm=require('node:vm'),crypto=require('node:crypto').webcrypto;
const cases=JSON.parse(fs.readFileSync(0,'utf8')),source=fs.readFileSync(process.argv[1],'utf8');
(async()=>{for(const [i,c] of cases.entries()){
 const ctx={window:{},document:{readyState:'loading',addEventListener(){}},location:{href:'https://demo.example.invalid/sub/index.html'},URL,Response,crypto,console};
 vm.runInNewContext(source,ctx);const api=async(path,body)=>ctx.window.fetch('/api'+path,body?{method:'POST',body:JSON.stringify(body)}:{});
 const response=await api('/flex/events',c.body),data=await response.json();
 if(response.ok!==c.possible)throw Error(`case ${i}: expected feasible=${c.possible}, got ${response.status}`);
 if(!response.ok)continue;
 const draw=await api('/flex/events/'+data.id+'/draw',{confirmed:true});if(!draw.ok)throw Error(`case ${i}: valid draw rejected`);
 const view=await(await api('/flex/events/'+data.id)).json();
 if(view.assignments.length<c.low||view.assignments.length>c.high)throw Error(`case ${i}: unbalanced own load`);
 for(const a of view.assignments)if(!c.allowed.includes(Number(a.recipient.name.slice(1))))throw Error(`case ${i}: excluded gift`);
 const repeated=await api('/flex/events/'+data.id+'/draw',{confirmed:true});if(repeated.status!==409)throw Error('Demo permits redraw');
 }
 console.log('PASS '+cases.length+' preview/real-solver cases, including 100 people and impossible Hall constraint');
})().catch(e=>{console.error(e);process.exit(1)});
'''
    result = subprocess.run(['node','-e',script,str(ROOT/'demo/flex-demo.js')],
                            input=json.dumps(cases),text=True,capture_output=True,timeout=12)
    assert result.returncode == 0, result.stdout+result.stderr
    assert f'PASS {len(cases)}' in result.stdout
