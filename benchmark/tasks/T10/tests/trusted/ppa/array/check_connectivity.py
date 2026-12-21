"""Count connected components of routed net geometry."""
from collections import defaultdict
import hashlib


def components(shapes):
    parent = list(range(len(shapes)))
    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index
    def join(left,right):
        parent[root(left)] = root(right)
    groups, layers = {}, defaultdict(list)
    for i,shape in enumerate(shapes):
        group=shape.get("group")
        if group is not None:
            if group in groups:
                join(i,groups[group])
            else:
                groups[group]=i
        layers[shape["layer"]].append(i)
    for indices in layers.values():
        active=[]
        for i in sorted(indices,key=lambda k:shapes[k]["bbox"][0]):
            x0,y0,x1,y1=shapes[i]["bbox"]
            active=[j for j in active if shapes[j]["bbox"][2]>=x0]
            for j in active:
                _,a0,_,a1=shapes[j]["bbox"]
                if y0<=a1 and a0<=y1:
                    join(i,j)
            active.append(i)
    return len({root(i) for i in range(len(shapes))})


def sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(4*1024**2),b''):
            digest.update(chunk)
    return digest.hexdigest()
