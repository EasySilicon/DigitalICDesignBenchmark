"""Independent, bounded symbolic checks. All data sources are in the harness."""
from pathlib import Path
import json,re,subprocess,os
from run_ppa import oss,digest

def check(rtl,tests,out,depth=None):
 out.mkdir(parents=True)
 entries=(rtl/'filelist.f').read_text().split()
 if not all(re.fullmatch(r'[a-zA-Z0-9_./-]+',e) and '..' not in e and not e.startswith(('/','-')) for e in entries):raise ValueError('invalid source path')
 depth=depth or json.loads((tests/'formal.json').read_text())['depth']
 (out/'prove.ys').write_text('read_slang --top sky_proof -I/rtl '+' '.join('/rtl/'+e for e in entries)+' /props.sv\nprep -top sky_proof -flatten\nasync2sync\nchformal -lower\ndffunmap\nopt_clean\nwrite_smt2 -wires proof.smt2\n')
 def run(cmd,name):
  args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session']
  for p,t in [('/usr','/usr'),('/bin','/bin'),('/lib','/lib'),('/lib64','/lib64'),(oss.resolve(),'/oss'),(rtl.resolve(),'/rtl'),((tests/'formal.sv').resolve(),'/props.sv')]:
   args+=['--ro-bind',str(p),t]
  args+=['--dev','/dev','--proc','/proc','--tmpfs','/tmp','--bind',str(out.resolve()),'/job','--chdir','/job','--',*cmd]
  with (out/name).open('w') as f:
   p=subprocess.run(args,stdout=f,stderr=subprocess.STDOUT,timeout=300,env=dict(PATH='/oss/bin:/usr/bin:/bin',HOME='/tmp'))
  return p.returncode,(out/name).read_text()
 rc,s=run(['/oss/bin/yosys','-Q','-m','slang','-s','prove.ys'],'compile.log')
 if rc and 'ERROR: Found logic loop' in s:
  # A coarse memory port can create a spurious dependency in SMT export.
  # Lower the memory to registers and repeat the identical problem.
  cfg=(out/'prove.ys').read_text().replace('opt_clean','memory_map; opt -full; dffunmap; opt_clean')
  (out/'expanded.ys').write_text(cfg)
  rc,s=run(['/oss/bin/yosys','-Q','-m','slang','-s','expanded.ys'],'expanded.log')
 if rc:
  errors=[l for l in s.splitlines() if '/rtl/' in l and 'error:' in l.lower()]
  if not errors:raise RuntimeError('formal elaboration failed')
  info=dict(depth=depth,safety='elaboration_failed',cover='skipped',failure=errors[0][:250])
  (out/'receipt.json').write_text(json.dumps(info,indent=2))
  return info
 if '; yosys-smt2-assume ' in (out/'proof.smt2').read_text():raise RuntimeError('unexpected assumption')
 smt=(out/'proof.smt2').read_text()
 info=dict(depth=depth,properties=digest(tests/'formal.sv'),assertions=smt.count('; yosys-smt2-assert '),covers=smt.count('; yosys-smt2-cover '))
 if not info['assertions'] or info['covers']>1:raise RuntimeError('invalid formal checks')
 for line in smt.splitlines():
  if line.startswith(('; yosys-smt2-assert ','; yosys-smt2-cover ')) and '/props.sv:' not in line:
   raise RuntimeError('unexpected property')
 for mode in ['safety','cover']:
  if mode=='cover' and not info['covers']:
   info['cover']='unreached'
   break
  cmd=['/oss/bin/yosys-smtbmc','-s','bitwuzla','--noprogress','-t',str(depth),'-m','sky_proof','--dump-vcd',mode+'.vcd']
  rc,s=run(cmd+(['-c'] if mode=='cover' else ['--presat'])+['proof.smt2'],mode+'.log')
  if rc==0 and 'Status: PASSED' in s:
   if mode=='cover' and not (out/'cover.vcd').exists():raise RuntimeError('no witness')
   info[mode]='pass'
  elif rc==1 and 'Status: FAILED' in s and mode=='safety' and 'Assert failed' in s and (out/'safety.vcd').exists():
   info.update(safety='counterexample',cover='skipped',failure=next(l for l in s.splitlines() if 'Assert failed' in l))
   break
  elif rc==1 and 'Unreached cover statement' in s and mode=='cover':info[mode]='unreached'
  else:raise RuntimeError('solver did not finish '+mode)
 if info['cover']=='unreached':
  extended=json.loads((tests/'formal.json').read_text()).get('extend',depth)
  if extended>depth:
   info=check(rtl,tests,out/'extended',extended)
   info['initial_depth']=depth
 (out/'receipt.json').write_text(json.dumps(info,indent=2))
 return info
if __name__=='__main__':
 import sys
 print(check(*map(Path,sys.argv[1:4])),flush=True)
