#!/usr/bin/env python3.12
"""Offline SKY130 HD evaluator. Run one frozen submission per process."""
import argparse,math,sys,subprocess,json,os,tempfile,re
from pathlib import Path
from simulate import simulate,tree_hash,snapshot,SubmissionError,digest
import map as mapping,formal
HOST=Path(__file__).resolve().parent
ROOT=HOST.parent
weights={'area_um2':15,'perf_time_ns':15,'power_w':10}
def profile(j):
 tools=[mapping.oss/"libexec/yosys-smtbmc",mapping.oss/"bin/bitwuzla",mapping.oss/'libexec/yosys',mapping.oss/'share/yosys/plugins/slang.so',mapping.old/'bin/yosys',mapping.old/'bin/yosys-abc',mapping.sta/'sta',mapping.lib]
 return {'tests':{k:v for k,v in tree_hash(j).items() if k!='reference.json' and '__pycache__' not in k},
 'engine':{f.name:digest(f) for f in sorted(HOST.iterdir()) if f.suffix in ('.py','.tcl')},
 'tools':[digest(f) for f in tools]}
def evaluate(t,source,j,run,gold):
 cfg=json.loads((j/'task.json').read_text())
 r=dict(task=t,run=str(run),profile=profile(j),functional_points=0,ppa_points=0,total=0,passed=False)
 stage='functional'
 try:
  if cfg['top']=='dma_2d':
   sys.path.insert(0,str(j))
   import dma
   f=dma.simulate(source,run,contract=j/'interface.sv',all_cases=True)
   f['all_passed']=f.pop('passed')
   if f['all_passed']:
    rows=re.findall(r'^(mixed_\d\d) PASS jobs=9 cycles=(\d+)$',(run/'simulation.log').read_text(),re.M)
    assert sorted(a for a,b in rows)==[f'mixed_{i:02}' for i in range(14) for _ in range(2)]
    f['perf_cycles']=sum(int(b)-5 for a,b in rows)
  else:
   files=snapshot(source,run/'rtl')
   f=simulate(j,run,files,cfg['top'],cfg['scenarios'],cfg.get('case_select',False))
  assert f['scenarios']==cfg['scenarios']
  r.update(functional=f)
  stage='formal'
  proof=formal.check(run/'rtl',j,run/'formal')
  verified=proof['safety']=='pass' and proof['cover']=='pass'
  dynamic=45*f['passed_scenarios']/f['scenarios']
  bonus=15*f['passed_scenarios']/f['scenarios'] if verified else 0
  r.update(formal=proof,dynamic_points=dynamic,formal_points=bonus,
           functional_points=dynamic+bonus,total=dynamic+bonus,passed=verified and f['all_passed'])
  if not verified:
   r['status']='formal_'+(proof['safety'] if proof['safety']!='pass' else 'unreached')
  elif f['all_passed']:
   stage='map'
   m=mapping.measure(run/'rtl',run/'ppa',cfg['top'],cfg['clock_ns'])
   stage='score'
   m['perf_time_ns']=f['perf_cycles']*m['period_ns']
   r['metrics']=m
   ref=r if gold else json.loads((j/'reference.json').read_text())
   assert r['profile']==ref['profile'] and ref['task']==t and ref['metrics']['setup_wns_ns']>=0
   points={k:v*min(1,.75*ref['metrics'][k]/m[k]) if m['setup_wns_ns']>=0 else 0 for k,v in weights.items()}
   r.update(points=points,ppa_points=sum(points.values()),total=60+sum(points.values()),status='measured' if m['setup_wns_ns']>=0 else 'setup_failed')
  else:r['status']='functional_failed'
 except SubmissionError as e:
  if 'receipt' in str(e) or 'simulation result' in str(e):raise
  r.update(status='rejected',reason=str(e))
 except subprocess.CalledProcessError as e:
  log=run/'compile.log' if stage=='functional' else run/'ppa/pre.log'
  errors=[l for l in log.read_text(errors='replace').splitlines() if ('%Error' in l or 'error:' in l.lower()) and '/rtl/' in l] if log.exists() else []
  if not errors:raise
  r.update(status='compile_failed' if stage=='functional' else 'synthesis_failed',reason=errors[0][:240])
 r['source']=tree_hash(run/'rtl') if (run/'rtl').exists() else {}
 (run/'grade.json').write_text(json.dumps(r,indent=2))
 if gold:
  assert r['status']=='measured' and abs(r['total']-90)<1e-8
  (j/'reference.json').write_text(json.dumps({k:v for k,v in r.items() if k!='run'},indent=2))
 return r
if __name__=='__main__':
 if not __debug__:raise RuntimeError('Python optimization disables integrity checks')
 p=argparse.ArgumentParser()
 p.add_argument('task');p.add_argument('rtl',type=Path);p.add_argument('--gold',action='store_true')
 p.add_argument('--tests',type=Path);p.add_argument('--reward',type=Path)
 p.add_argument('--out',type=Path,default=Path(os.getenv('SKY_RUNS',Path(tempfile.gettempdir())/'sky130-runs')))
 a=p.parse_args();assert re.fullmatch('T(?:1[1-9]|20)',a.task)
 d=ROOT/'tasks'/a.task
 if a.gold:assert a.rtl.resolve()==(d/'solution/rtl').resolve() and not a.tests and not a.reward
 j=(a.tests or d/'tests/trusted').resolve()
 a.out.mkdir(parents=True,exist_ok=True)
 run=Path(tempfile.mkdtemp(prefix=a.task+'-',dir=a.out.resolve()))
 print(run,flush=True)
 r=evaluate(a.task,a.rtl.absolute(),j,run,a.gold)
 if a.reward:
  a.reward.parent.mkdir(exist_ok=True,parents=True)
  a.reward.write_text(str(r['total']/100)+'\n')
 print(r['status'],r['total'],flush=True)
