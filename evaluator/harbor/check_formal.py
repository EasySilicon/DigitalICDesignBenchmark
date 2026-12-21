from pathlib import Path
import json,re,sys,concurrent.futures as cf
import os,tempfile
root=Path(__file__).resolve().parent
from workspace import PILOTS
for sub in ('ppa', 'formal'):
 sys.path.insert(0,str(root.parents[1]/'tasks/dma-2d/tests/trusted'/sub))
import run_formal as formal
out=Path(os.environ['SKY_RUNS'])
out.mkdir(parents=True,exist_ok=True)
r=Path(tempfile.mkdtemp(prefix='controls-',dir=out))
print(r,flush=True)
def run(pair):
 t,port=pair
 d=root.parents[1]/'tasks'/t; top=json.loads((d/'tests/trusted/ppa/config.json').read_text())['top']
 dest=r/t/'rtl';dest.mkdir(parents=True)
 text=(d/'solution/rtl'/(top+'.sv')).read_text()
 iface=(d/'tests/trusted/interface_ref.sv').read_text()
 typ=re.search(r'output\s+(logic[^,;\n]*?)\s+'+port+r'\b',iface)
 assert typ,t
 new=re.sub(r'module\s+'+top+r'\b','module original',text)+'\n'+iface.replace('endmodule',f"""{typ[1]} clean_port;
    original impl(.{port}(clean_port),.*);
    assign {port}=clean_port ^ 1'b1;
endmodule""")
 (dest/'bad.sv').write_text(new)
 (dest/'filelist.f').write_text('bad.sv\n')
 info=formal.check(dest,d/'tests/trusted/formal',r/t/'formal')
 print(t,port,info['safety'],flush=True)
 assert info['safety']=='counterexample'

ports={'T11':'wr_data','T12':'req_strb','T13':'out_data',
       'T14':'rsp_rdata','T15':'m_data','T16':'out_value',
       'T17':'out_sample','T18':'m_data','T19':'m_data',
       'T20':'rsp_tag'}
ports={PILOTS[k]:v for k,v in ports.items()}
assert set(ports)=={d.name for d in (root.parents[1]/'tasks').iterdir()}
with cf.ThreadPoolExecutor(4) as pool:list(pool.map(run,ports.items()))
