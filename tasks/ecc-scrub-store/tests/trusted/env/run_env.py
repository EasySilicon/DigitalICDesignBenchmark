import run_ppa as mapping
from run_sim_verilator import tree_hash,digest

def profile(j):
 tools=[mapping.oss/"libexec/yosys-smtbmc",mapping.oss/"bin/bitwuzla",mapping.oss/'libexec/yosys',mapping.oss/'share/yosys/plugins/slang.so',mapping.old/'bin/yosys',mapping.old/'bin/yosys-abc',mapping.sta/'sta',mapping.lib]
 return {'tests':{k:v for k,v in tree_hash(j).items() if k!='ppa/reference.json' and '__pycache__' not in k},

 'tools':[digest(f) for f in tools]}
