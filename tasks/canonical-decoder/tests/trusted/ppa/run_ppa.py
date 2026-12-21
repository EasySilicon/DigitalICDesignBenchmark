from pathlib import Path
from fanout import buffer
import os,subprocess,re,hashlib,json,sys,math
HERE=Path(__file__).resolve().parent
rt=Path(os.environ['SKY_TOOLS'])
oss=rt/'oss-cad-suite'
old=Path(os.environ['SKY_MAP'])
sta=rt/'opensta-native'
lib=Path(os.environ['SKY_LIB'])
def digest(f):
 with f.open('rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
def measure(rtl,d,top,clock=12):
 d.mkdir(parents=True)
 assert digest(lib)=='ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9'
 entries=(rtl/'filelist.f').read_text().split()
 assert entries and all(re.fullmatch('[A-Za-z0-9_./-]+',e) and not e.startswith(('/','-')) and '..' not in e for e in entries)
 assert re.fullmatch('[a-z0-9_]+',top)
 (d/'pre.ys').write_text(f"""read_liberty -lib sky.lib
read_slang --top {top} -I/rtl {' '.join('/rtl/'+f for f in entries)}
synth -flatten -top {top} -noabc
dfflibmap -liberty sky.lib
write_rtlil tmp.il
""")
 (d/'post.ys').write_text("""read_rtlil tmp.il
abc -liberty sky.lib -fast
clean
check -assert -mapped
write_json raw.json
""")
 (d/'timing.tcl').write_bytes((HERE/'timing.tcl').read_bytes())
 def call(cmd,log):
  args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session']
  for p,t in [('/usr','/usr'),('/bin','/bin'),('/lib','/lib'),('/lib64','/lib64'),(oss.resolve(),'/oss'),(old,'/mapper'),(sta,'/sta'),(rtl.resolve(),'/rtl')]:
   args+=['--ro-bind',str(p),t]
  args+=['--dev','/dev','--proc','/proc','--tmpfs','/tmp','--bind',str(d.resolve()),'/job','--ro-bind',str(lib),'/job/sky.lib','--chdir','/job','--',*cmd]
  with (d/log).open('w') as f:subprocess.run(args,check=True,stdout=f,stderr=subprocess.STDOUT,timeout=1800,env=dict(PATH='/usr/bin:/bin',HOME='/tmp',TOP=top,CLOCK=str(clock)))
  return (d/log).read_text()
 call(['/oss/bin/yosys','-Q','-m','slang','-s','pre.ys'],'pre.log')
 syn=call(['/mapper/bin/yosys','-Q','-s','post.ys'],'post.log')
 buffer(d,top)
 syn=call(['/mapper/bin/yosys','-Q','-p','read_json buffered.json; check -assert -mapped; stat -liberty sky.lib; write_verilog -noattr -noexpr -nodec out.v'],'mapped.log')
 rpt=call(['/sta/sta','-no_init','-exit','timing.tcl'],'sta.log')
 if re.search('^Error:|not found|black box',rpt,re.M|re.I):raise RuntimeError('STA failure')
 area=float(re.search(r'Chip area for module .*?:\s*([.0-9]+)',syn)[1])
 wns=float(re.search(r'worst slack max ([-.0-9]+)',rpt)[1])
 power=float(re.search(r'^Total\s+\S+\s+\S+\s+\S+\s+(\S+)',rpt,re.M)[1])
 assert all(math.isfinite(v) and v>0 for v in (area,power,clock-wns))
 return dict(area_um2=area,setup_wns_ns=wns,period_ns=clock-wns,power_w=power,netlist=digest(d/'out.v'))
if __name__=='__main__':print(measure(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]),flush=True)
