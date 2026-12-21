"""Complete OpenDB geometry: path shapes plus explicit RECT patch metal.

The pinned SWIG binding hides dbWireShapeItr. dbWirePathItr intentionally
skips RECT; supplement it using the public decoder and raw RECT operands.
"""
import odb


def bbox_tuple(box):
    return (box.xMin(), box.yMin(), box.xMax(), box.yMax())


def transform_rect(transform, box):
    first = odb.Point(box.xMin(), box.yMin())
    second = odb.Point(box.xMax(), box.yMax())
    transform.apply(first)
    transform.apply(second)
    return (
        min(first.x(), second.x()),
        min(first.y(), second.y()),
        max(first.x(), second.x()),
        max(first.y(), second.y()),
    )


def path_shapes(net):
    wire = net.getWire()
    if wire is None:
        return
    iterator = odb.dbWirePathItr()
    path = odb.dbWirePath()
    shape = odb.dbWirePathShape()
    iterator.begin(wire)
    while iterator.getNextPath(path):
        while iterator.getNextShape(shape):
            obj = shape.shape
            if obj.isVia():
                x, y = obj.getViaXY()
                via = obj.getTechVia() or obj.getVia()
                for box in via.getBoxes():
                    layer = box.getTechLayer()
                    if layer is None:
                        continue
                    yield {
                        "kind": "route_via",
                        "net": net.getName(),
                        "layer": layer.getName(),
                        "bbox": (
                            box.xMin() + x,
                            box.yMin() + y,
                            box.xMax() + x,
                            box.yMax() + y,
                        ),
                        "via": via.getName(),
                        "origin": (x, y),
                    }
            else:
                layer = obj.getTechLayer()
                if layer is None:
                    continue
                yield {
                    "kind": "route_segment",
                    "net": net.getName(),
                    "layer": layer.getName(),
                    "bbox": bbox_tuple(obj.getBox()),
                }


POLICY='OpenDB_paths_plus_explicit_RECT_decoder'


def wire_shapes(net):
    yield from path_shapes(net)
    wire=net.getWire()
    if wire is None:
        return
    decoder=odb.dbWireDecoder(); decoder.begin(wire)
    while True:
        opcode=decoder.next()
        if opcode==odb.dbWireDecoder.END_DECODE:
            break
        if opcode!=odb.dbWireDecoder.RECT:
            continue
        index=decoder.getJunctionId()
        raw=wire.getOpcode(index)
        raw=raw if isinstance(raw,int) else ord(raw)
        if raw&31!=14 or index+3>=wire.length():
            raise ValueError('unexpected RECT wire encoding')
        x,y=wire.getCoord(index)
        dx0,dy0,dx1,dy1=[wire.getData(index+i) for i in range(4)]
        yield dict(kind='route_patch',net=net.getName(),layer=decoder.getLayer().getName(),
                   bbox=(x+dx0,y+dy0,x+dx1,y+dy1),wire_index=index)
