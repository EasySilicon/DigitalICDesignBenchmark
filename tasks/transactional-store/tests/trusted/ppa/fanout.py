"""Bound non-clock pin fanout using non-inverting HD buffers."""
from collections import defaultdict
import json
def buffer(path,top):
 doc=json.loads((path/'raw.json').read_text())
 m=doc['modules'][top]
 cells=m['cells']
 loads=defaultdict(list)
 clk=m['ports']['clk']['bits'][0]
 ids=[b for item in [*m['ports'].values(),*m['netnames'].values()] for b in item['bits'] if type(b)==int]
 for name,c in cells.items():
  if not c['type'].startswith('sky130_fd_sc_hd__'):raise ValueError(c['type'])
  for pin,bits in c['connections'].items():
   for idx,b in enumerate(bits):
    if type(b)==int:
     ids.append(b)
     if b!=clk and c['port_directions'][pin]=='input':loads[b].append((name,pin,idx))
 serial=max(ids)
 for root,pins in sorted(loads.items()):
  while len(pins)>12:
   parents=[]
   for i in range(0,len(pins),12):
    serial+=1
    name='$sky_buffer$'+str(serial)
    assert name not in cells
    cells[name]=dict(hide_name=1,type='sky130_fd_sc_hd__buf_4',parameters={},attributes={},port_directions={'A':'input','X':'output'},connections={'A':[root],'X':[serial]})
    for cname,pin,idx in pins[i:i+12]:
     conn=cells[cname]['connections'][pin]
     assert conn[idx]==root
     conn[idx]=serial
    parents.append((name,'A',0))
   pins=parents
 (path/'buffered.json').write_text(json.dumps(doc,separators=(',',':')))
