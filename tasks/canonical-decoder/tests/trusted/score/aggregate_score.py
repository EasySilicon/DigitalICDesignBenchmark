#!/usr/bin/env python3.12
"""Offline SKY130 HD evaluator. Run one frozen submission per process."""
import argparse,math,sys,subprocess,json,os,tempfile,re
from pathlib import Path
TRUSTED=Path(__file__).resolve().parents[1]
for sub in ('env','check','sim_xz','common','sim_verilator','formal','ppa','cdc'):
 sys.path.insert(0,str(TRUSTED/sub))
import run_cdc
from run_sim_verilator import simulate,SubmissionError
from run_check import snapshot
import run_sim_xz
import run_ppa as mapping,run_formal as formal
from run_env import profile, tree_hash
def evaluate(t,source,j,run,gold):
 cfg=json.loads((j/'ppa/config.json').read_text())
 scoring=json.loads((j/'ppa/scoring.json').read_text())
 weights=scoring['ppa_weights']
 fraction=scoring['legacy_fraction' if os.getenv('SKY_PROFILE')=='sky90' else 'reference_fraction']
 r=dict(task=t,run=str(run),profile=profile(j),functional_points=0,ppa_points=0,total=0,passed=False)
 stage='functional'
 try:
  if cfg['top']=='dma_2d':

   import dma
   f=dma.simulate(source,run,contract=j/'interface_ref.sv',all_cases=True)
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
  r['sim_xz']=run_sim_xz.check(run/'rtl',j,run/'sim_xz')
  stage='clock'
  r['clock_domain']=run_cdc.check(run/'rtl',j,run/'cdc')
  stage='formal'
  proof=formal.check(run/'rtl',j/'formal',run/'formal')
  verified=proof['safety']=='pass' and proof['cover']=='pass'
  dynamic=scoring["clause_weights"]["F01"]*f['passed_scenarios']/f['scenarios']
  bonus=scoring["clause_weights"]["T01"]*f['passed_scenarios']/f['scenarios'] if verified else 0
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
   ref=r if gold else json.loads((j/'ppa/reference.json').read_text())
   assert r['profile']==ref['profile'] and ref['task']==t and ref['metrics']['setup_wns_ns']>=0
   points={k:v*min(1,fraction*ref['metrics'][k]/m[k]) if m['setup_wns_ns']>=0 else 0 for k,v in weights.items()}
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
  assert r['status']=='measured' and abs(r['total']-100*scoring['oracle_expected_reward'])<1e-8
  (j/'ppa/reference.json').write_text(json.dumps({k:v for k,v in r.items() if k!='run'},indent=2))
 return r
if __name__=='__main__':
 if not __debug__:raise RuntimeError('Python optimization disables integrity checks')
 cfg=json.loads((TRUSTED/'ppa/config.json').read_text())
 task=cfg['task']
 gold=sys.argv[1:]==['--gold']
 if gold:
  assert 'SKY_PROFILE' not in os.environ
  rtl=TRUSTED.parents[1]/'solution/rtl'
 else:
  rtl=Path(os.environ['WORK_DIR']).absolute()/'rtl'
 logs=Path(os.environ.get('VERIFIER_LOGS_DIR','/logs/verifier')).absolute()
 out=Path(os.environ.get('SKY_RUNS',logs/'runs')).absolute()
 out.mkdir(parents=True,exist_ok=True)
 run=Path(tempfile.mkdtemp(prefix=task+'-',dir=out))
 print(run,flush=True)
 r=evaluate(task,rtl,TRUSTED,run,gold)
 if not gold:
  logs.mkdir(parents=True,exist_ok=True)
  reward=Path(os.environ.get('REWARD',logs/'reward.txt'))
  reward.parent.mkdir(parents=True,exist_ok=True)
  r['score']={'hard_gates_passed':'clock_domain' in r,
              'functional_points':r['functional_points'],'ppa_eligible':r['passed'],
              'ppa_points':r['ppa_points'],'total_points':r['total']}
  stages=logs/'stage_reports'
  stages.mkdir(exist_ok=True)
  for name,key in [('env','profile'),('check','source'),('cdc','clock_domain'),('formal','formal'),
                   ('sim_xz','sim_xz'),('sim_verilator','functional'),('ppa','metrics'),('score','score')]:
   (stages/(name+'.json')).write_text(json.dumps(r.get(key,{'status':'not_run'}))+'\n')
  (logs/'grade_report.json').write_text(json.dumps(r,indent=2)+'\n')
  reward.write_text(str(r['total']/100)+'\n')
 print(r['status'],r['total'],flush=True)
