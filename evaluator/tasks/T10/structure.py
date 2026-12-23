#!/usr/bin/env python3
"""Automatic T10 PE mesh check on a Yosys elaborated netlist."""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import hashlib
import shlex
import json
from subprocess import TimeoutExpired
from evaluator.physical.slang_frontend import yosys_command
import re
import subprocess
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path

from evaluator.public_check import sources_from_filelist

TOP = "npu_systolic_matmul_16x16"
# Slang lowers an ``always_ff`` with an asynchronous reset and an implicit
# hold path to $aldff.  It is still a state element for link, accumulator, and
# state-budget analysis, just as the equivalent $adffe form is.
FLOP_TYPES = {"$dff", "$adff", "$aldff", "$sdff", "$dffe", "$adffe", "$sdffe"}
# The original controller/result-storage allowance is 262144 bits.  A shell
# registered 16x16 mesh needs exactly 240 horizontal and 240 vertical links,
# each carrying one 64-bit operand and one 28-bit token.
MAX_NON_PE_STATE_BITS = 262144 + 2 * 240 * (64 + 28)
STREAM_PORTS = {
    "clk": ("input", 1), "rst_n": ("input", 1),
    "in_valid": ("input", 1), "in_ready": ("output", 1),
    "in_start": ("input", 1), "in_block_id": ("input", 16),
    "mode": ("input", 4), "a_scale": ("input", 256),
    "b_scale": ("input", 256), "a_data": ("input", 1024),
    "b_data": ("input", 1024), "out_ready": ("input", 1),
    "out_valid": ("output", 4), "out_block_id": ("output", 64),
    "out_row": ("output", 16), "out_data": ("output", 4096),
}


def _paths(edges: dict[int, int], size: int = 256) -> list[list[int]] | None:
    if len(edges) != 240 or len(set(edges.values())) != 240:
        return None
    starts = set(range(size)) - set(edges.values())
    if len(starts) != 16:
        return None
    paths = []
    seen = set()
    for start in sorted(starts):
        path = []
        node = start
        while node not in seen:
            seen.add(node)
            path.append(node)
            if node not in edges:
                break
            node = edges[node]
        if len(path) != 16 or node in edges:
            return None
        paths.append(path)
    return paths if len(seen) == size else None


def _zero_gated_operand(pe: dict, input_port: str, output_port: str) -> frozenset | None:
    """Prove an ordered operand passes a scalar control mux, or becomes zero.

    The selector must be stateless and independent of both operand buses; a
    data-dependent mask, permutation or alternate data source is not a link.
    """
    operand = pe["ports"][input_port]["bits"]
    output = pe["ports"][output_port]["bits"]
    cells = pe.get("cells", {})
    allowed = {bit for port in pe["ports"].values()
               if port["direction"] == "input" and len(port["bits"]) == 1
               for bit in port["bits"] if isinstance(bit, int)}
    forbidden = {bit for port in pe["ports"].values()
                 if port["direction"] == "input" and len(port["bits"]) >= 64
                 for bit in port["bits"] if isinstance(bit, int)}
    drivers = defaultdict(list)
    for cell in cells.values():
        for port, direction in cell.get("port_directions", {}).items():
            if direction == "output":
                for bit in cell["connections"].get(port, []):
                    if isinstance(bit, int):
                        drivers[bit].append(cell)
    muxes = [cell for cell in cells.values() if cell["type"] == "$mux" and
             cell["connections"].get("Y") == output]
    if len(muxes) != 1:
        return None
    conn = muxes[0]["connections"]
    if len(conn.get("S", [])) != 1 or conn.get("B") != operand or \
            conn.get("A") != ["0"] * len(operand):
        return None
    todo, seen, terms = list(conn["S"]), set(), set()
    while todo:
        bit = todo.pop()
        if bit == "0":
            return None
        if bit == "1" or bit in seen:
            continue
        seen.add(bit)
        if bit in forbidden:
            return None
        if bit in allowed:
            terms.add(bit)
            continue
        if len(drivers.get(bit, [])) != 1:
            return None
        cell = drivers[bit][0]
        if cell["type"] not in {"$and", "$logic_and", "$reduce_bool"}:
            return None
        todo.extend(bit for port, direction in cell["port_directions"].items()
                    if direction == "input" for bit in cell["connections"][port])
    return frozenset(terms) if terms else None


def _valid_wavefront_ages(module: dict, connections: list[dict], pe: dict,
                          terms: frozenset) -> list[int] | None:
    """Prove a positive valid token advances one clock per PE hop."""
    ports = module.get("ports", {})
    if any(name not in ports or len(ports[name]["bits"]) != 1
           for name in ("clk", "rst_n", "in_valid", "in_ready")):
        return None
    clock, reset, valid, ready = (ports[name]["bits"][0]
                                  for name in ("clk", "rst_n", "in_valid", "in_ready"))
    scalar_ports = {data["bits"][0]: name for name, data in pe["ports"].items()
                    if data["direction"] == "input" and len(data["bits"]) == 1}
    if not terms <= scalar_ports.keys():
        return None
    drivers = defaultdict(list)
    for cell in module["cells"].values():
        for port, direction in cell.get("port_directions", {}).items():
            if direction == "output":
                for index, bit in enumerate(cell["connections"].get(port, [])):
                    if isinstance(bit, int):
                        drivers[bit].append((cell, port, index))
    memo = {}
    def binary_parameter(value):
        if type(value) is int:
            return value
        if isinstance(value, str) and value and set(value) <= {"0", "1"}:
            return int(value, 2)
        return None

    def trace(bit, visiting):
        if bit == valid:
            return 0, 1
        if bit == ready and ready != "1":
            return 0, 2
        if bit in (reset, "1"):
            return 0, 0
        if bit in memo:
            return memo[bit]
        if bit in visiting or len(drivers.get(bit, [])) != 1:
            return None
        cell, port, index = drivers[bit][0]
        conn = cell["connections"]
        visiting = visiting | {bit}
        params = cell.get("parameters", {})
        positive_clock = binary_parameter(params.get("CLK_POLARITY", "1")) == 1
        reset_valid = cell["type"] != "$adff" or (
            conn.get("ARST") == [reset] and binary_parameter(params.get("ARST_POLARITY", "1")) == 0 and
            binary_parameter(params.get("ARST_VALUE", "1")) == 0)
        if cell["type"] in {"$dff", "$adff"} and port == "Q" and positive_clock and reset_valid and \
                conn.get("CLK") == [clock] and index < len(conn.get("D", [])):
            value = trace(conn["D"][index], visiting)
            result = (value[0] + 1, value[1]) if value and value[1] & 1 else None
        elif cell["type"] in {"$and", "$logic_and", "$reduce_bool"} and port == "Y":
            inputs = [b for name, direction in cell["port_directions"].items()
                      if direction == "input" for b in conn[name]]
            parts = [trace(b, visiting) for b in inputs]
            valid_parts = [part for part in parts if part and part[1] & 1]
            delayed_ready = len(valid_parts) == 1 and valid_parts[0][0] > 0 and any(
                part and part[1] & 2 and not part[1] & 1 for part in parts)
            if all(part is not None for part in parts) and len(valid_parts) == 1 and not delayed_ready:
                flags = 0
                for part in parts:
                    flags |= part[1]
                result = valid_parts[0][0], flags
            else:
                result = None
        else:
            result = None
        memo[bit] = result
        return result
    ages = []
    for conn in connections:
        values = [conn[scalar_ports[bit]][0] for bit in terms]
        traces = [trace(bit, set()) for bit in values if bit not in (reset, "1")]
        if len(traces) != 1 or traces[0] is None or not traces[0][1] & 1 or \
                (ready != "1" and not traces[0][1] & 2):
            return None
        ages.append(traces[0][0])
    return ages


def _shell_registered_meshes(module: dict, connections: list[dict],
                              input_ports: list[str],
                              pe: dict | None = None) -> list[tuple[str, list[list[int]]]]:
    """Find PE-input chains advanced by one register in the enclosing mesh.

    A physical implementation may keep the wavefront register in the tile
    shell instead of inside the PE macro.  In that form each edge has the
    current PE input on a flop D pin and the adjacent PE input on its Q pin.
    Match every ordered D/Q bit pair, independently of how the frontend groups
    flops into cells. Operand bits may share a wider cell with scale/control
    bits, or be split between several cells. Exact bus correspondence still
    rejects partial buses, permutations, fanout trees, and skipped PE stages.
    """
    flops = [cell for cell in module["cells"].values()
             if cell["type"] in FLOP_TYPES]
    registered_sources = {}
    ambiguous = set()
    for flop in flops:
        for d_bit, q_bit in zip(flop["connections"].get("D", ()),
                                flop["connections"].get("Q", ())):
            if not isinstance(q_bit, int):
                continue
            if q_bit in registered_sources:
                ambiguous.add(q_bit)
            registered_sources[q_bit] = d_bit
    meshes = []
    for input_port in input_ports:
        sources = {tuple(conn[input_port]): index
                   for index, conn in enumerate(connections)}
        if len(sources) != len(connections):
            continue
        # A retained PE can expose a separate output pin that is literally
        # wired to this input or zero-gated by a data-independent control.
        # Parent RTLIL bit IDs remain distinct across the cell boundary.
        aliases, gated_ages = [], []
        if pe is not None:
            for port, data in pe["ports"].items():
                if data["direction"] != "output":
                    continue
                if data["bits"] == pe["ports"][input_port]["bits"]:
                    aliases.append(port)
                elif terms := _zero_gated_operand(pe, input_port, port):
                    ages = _valid_wavefront_ages(module, connections, pe, terms)
                    if ages is not None:
                        aliases.append(port)
                        gated_ages.append(ages)
        conflicting = set()
        for index, conn in enumerate(connections):
            for port in aliases:
                bits = tuple(conn[port])
                if bits in sources and sources[bits] != index:
                    conflicting.add(bits)
                sources[bits] = index
        for bits in conflicting:
            sources.pop(bits)
        edges = {}
        for receiver, conn in enumerate(connections):
            q_bits = conn[input_port]
            if any(bit in ambiguous or bit not in registered_sources
                   for bit in q_bits):
                continue
            d_bits = tuple(registered_sources[bit] for bit in q_bits)
            source = sources.get(d_bits)
            if source is not None and source != receiver:
                if source in edges and edges[source] != receiver:
                    edges[source] = -1
                else:
                    edges[source] = receiver
        edges = {source: receiver for source, receiver in edges.items()
                 if receiver >= 0}
        paths = _paths(edges)
        if paths is not None and all(
                ages[receiver] == ages[source] + 1
                for ages in gated_ages for source, receiver in edges.items()):
            meshes.append((input_port, paths))
    return meshes


def _cone(module: dict, target: list[int],
          include_registers: bool = False,
          modules: dict | None = None) -> set[int]:
    """Trace dependencies, including registered result memories, backward."""
    driver: dict[int, tuple[dict, str]] = {}
    memory_writes: dict[str, list[dict]] = defaultdict(list)
    for cell in module["cells"].values():
        if cell["type"] in {"$memwr", "$memwr_v2"}:
            memory_writes[cell["parameters"]["MEMID"]].append(cell)
        if (cell["type"] in FLOP_TYPES and not include_registers) or \
                (not cell["type"].startswith("$") and
                 (modules is None or cell["type"] not in modules)):
            continue
        for port, direction in cell["port_directions"].items():
            if direction == "output":
                for bit in cell["connections"][port]:
                    if isinstance(bit, int):
                        driver[bit] = (cell, port)
    visited_bits = set(target)
    visited_cells = set()
    todo = deque(target)
    while todo:
        bit = todo.popleft()
        driven = driver.get(bit)
        if driven is None or (id(driven[0]), driven[1]) in visited_cells:
            continue
        cell, driven_port = driven
        visited_cells.add((id(cell), driven_port))
        if modules is not None and cell["type"] in modules:
            child = modules[cell["type"]]
            child_cone = _cone(child, child["ports"][driven_port]["bits"],
                               include_registers=include_registers,
                               modules=modules)
            for port, description in child["ports"].items():
                if description["direction"] != "input" or not \
                        set(description["bits"]) & child_cone:
                    continue
                for source in cell["connections"][port]:
                    if isinstance(source, int) and source not in visited_bits:
                        visited_bits.add(source)
                        todo.append(source)
            continue
        if cell["type"] in {"$memrd", "$memrd_v2"}:
            for write in memory_writes.get(cell["parameters"]["MEMID"], []):
                for source in write["connections"]["DATA"]:
                    if isinstance(source, int) and source not in visited_bits:
                        visited_bits.add(source)
                        todo.append(source)
        for port, direction in cell["port_directions"].items():
            if direction == "input":
                for source in cell["connections"][port]:
                    if isinstance(source, int) and source not in visited_bits:
                        visited_bits.add(source)
                        todo.append(source)
    return visited_bits


def _registered_port(module: dict, bits: list[int]) -> dict | None:
    for cell in module["cells"].values():
        if cell["type"] in FLOP_TYPES and cell["connections"].get("Q") == bits:
            return cell
    return None


def _registered_forward_d_cone(module: dict, output_bits: list[int],
                               input_bits: set[int]) -> set[int] | None:
    """Trace a registered PE link through stateless output logic.

    A complementary state encoding may put a NOT after the generic FF even
    though the mapped technology FF drives the output from QN directly.
    Require every output bit to depend on FF state, and reject any direct
    combinational path from a PE data input to the link output.
    """
    flops = [cell for cell in module["cells"].values()
             if cell["type"] in FLOP_TYPES]
    selected: dict[int, dict] = {}
    for bit in output_bits:
        upstream = _cone(module, [bit])
        if input_bits & upstream:
            return None
        driving_flops = [cell for cell in flops
                         if set(cell["connections"]["Q"]) & upstream]
        if not driving_flops:
            return None
        for cell in driving_flops:
            selected[id(cell)] = cell
    sources = set()
    for cell in selected.values():
        sources.update(_cone(module, cell["connections"]["D"]))
    return sources


def _registered_d_cone(module: dict, bits: list[int], modules: dict,
                       visited: set[str] | None = None) -> set[int] | None:
    """Prove direct registered output wiring and return its D dependencies.

    Register banks, slices and repeated sign bits need not match one whole
    Q vector. Known constant padding is harmless, but every dynamic output bit
    must come directly from state, including through retained child ports.
    Combinational output logic and ambiguous drivers are not accepted here.
    """
    visited = set() if visited is None else visited
    selected = set(bits)
    if any(not isinstance(bit, int) and bit not in ("0", "1") for bit in selected):
        return None
    selected = {bit for bit in selected if isinstance(bit, int)}
    if not selected:
        return None
    drivers = defaultdict(list)
    for cell in module["cells"].values():
        for port, direction in cell["port_directions"].items():
            if direction != "output":
                continue
            for index, bit in enumerate(cell["connections"][port]):
                if bit in selected:
                    drivers[bit].append((cell, port, index))
    sources = set()
    children = {}
    for bit in selected:
        entries = drivers[bit]
        if not entries:
            return None
        # The same child may expose an aliased bit more than once. Those are
        # wires from one source, whereas different cells are multiple drivers.
        cell, port, index = entries[0]
        if any(other is not cell for other, _, _ in entries):
            return None
        kind = cell["type"]
        if kind in FLOP_TYPES:
            if any(pin != "Q" or position != index for _, pin, position in entries):
                return None
            sources.add(cell["connections"]["D"][index])
        elif kind in modules and kind not in visited:
            child = modules[kind]
            child_targets = children.setdefault(id(cell), (cell, set()))[1]
            aliases = {child["ports"][pin]["bits"][position]
                       for _, pin, position in entries}
            if len(aliases) != 1:
                return None
            child_targets.update(aliases)
        else:
            return None
    for cell, targets in children.values():
        kind = cell["type"]
        child = modules[kind]
        child_cone = _registered_d_cone(child, list(targets), modules, visited | {kind})
        if child_cone is None:
            return None
        # Map individual bits, not whole ports: an unused register slice must
        # not supply apparent operand dependencies. Include output aliases to
        # preserve held-register feedback visible at the parent boundary.
        for port, description in child["ports"].items():
            for index, child_bit in enumerate(description["bits"]):
                if child_bit in child_cone:
                    sources.add(cell["connections"][port][index])
    return _cone(module, list(sources), include_registers=True, modules=modules)


def _feedback_on_result_path(module: dict, bits: list[int], modules: dict,
                             visited: set[str] | None = None) -> bool:
    """Find a result-path register whose own Q contributes to its next D."""
    upstream = _cone(module, bits, include_registers=True)
    for cell in module["cells"].values():
        if cell["type"] in FLOP_TYPES:
            q = set(cell["connections"]["Q"])
            if q & upstream and q & _cone(module, cell["connections"]["D"],
                                           modules=modules):
                return True
    visited = set() if visited is None else visited
    for cell in module["cells"].values():
        kind = cell["type"]
        if kind not in modules or kind in visited:
            continue
        child = modules[kind]
        for port, direction in cell["port_directions"].items():
            if direction == "output" and set(cell["connections"][port]) & upstream:
                if _feedback_on_result_path(child, child["ports"][port]["bits"],
                                            modules, visited | {kind}):
                    return True
    return False


def _local_state_bits(module: dict) -> int:
    flop_bits = sum(len(cell["connections"]["Q"])
                    for cell in module["cells"].values()
                    if cell["type"] in FLOP_TYPES)
    declared_memories = sum(memory["width"] * memory["size"]
                            for memory in module.get("memories", {}).values())
    collected_memories = 0
    for cell in module["cells"].values():
        if cell["type"] == "$mem_v2":
            params = cell["parameters"]
            collected_memories += int(params["WIDTH"], 2) * int(params["SIZE"], 2)
    return flop_bits + max(declared_memories, collected_memories)


def _non_pe_state_bits(modules: dict, module_name: str, pe_kind: str) -> int:
    module = modules[module_name]
    state = _local_state_bits(module)
    for cell in module["cells"].values():
        if cell["type"] in modules and cell["type"] != pe_kind:
            state += _non_pe_state_bits(modules, cell["type"], pe_kind)
    return state


def _control_cone(module: dict) -> set:
    # Bit-blasted registers often share the same clock/reset. Trace each
    # distinct control vector once instead of rebuilding its driver map for
    # every register; the union of reachable bits is unchanged.
    targets = {tuple(cell["connections"][pin])
               for cell in module["cells"].values()
               if cell["type"] in FLOP_TYPES
               for pin in ("CLK", "ARST", "SRST")
               if pin in cell["connections"]}
    return set().union(*(_cone(module, bits) for bits in targets))


def _operand_origins(module: dict, targets: list[int]) -> dict[int, int]:
    """Trace top-level operand bits through packet wiring and skew registers.

    Masks identify external A/B bit origins, not signal names inside a PE.
    Registers, muxes and bitwise cells preserve bit positions. Other cells
    conservatively depend on every input bit, so arithmetic cannot make an
    unproved packet slice appear to be an independent operand bit. Solve the
    graph to a fixed point: cutting register feedback during recursive DFS
    could otherwise miss a data dependency.
    """
    sources = module["ports"]["a_data"]["bits"] + module["ports"]["b_data"]["bits"]
    origins = {bit: 1 << index for index, bit in enumerate(sources)}
    drivers = {}
    ambiguous = set()
    for cell in module["cells"].values():
        for port, direction in cell["port_directions"].items():
            if direction != "output":
                continue
            for index, bit in enumerate(cell["connections"][port]):
                if not isinstance(bit, int):
                    continue
                if bit in drivers:
                    ambiguous.add(bit)
                drivers[bit] = (cell, index)

    def at(cell, port, index):
        bits = cell["connections"].get(port, [])
        if index < len(bits):
            return [bits[index]]
        signed = cell.get("parameters", {}).get(port + "_SIGNED", "0")
        signed = int(signed, 2) if isinstance(signed, str) else signed
        return bits[-1:] if signed else []

    def dependencies(bit):
        if bit in ambiguous:
            raise ValueError("packed operand injection has multiple drivers")
        driven = drivers.get(bit)
        if driven is None or bit in origins:
            return []
        cell, index = driven
        kind, conn = cell["type"], cell["connections"]
        if not kind.startswith("$"):
            # Retained PE outputs are a boundary, never a source of fresh
            # external operands at the beginning of a mesh row/column.
            return []
        if kind in FLOP_TYPES:
            return (at(cell, "D", index) + at(cell, "AD", index) +
                    [b for p, direction in cell["port_directions"].items()
                     if direction == "input" and p not in {"D", "AD"}
                     for b in conn[p]])
        if kind in {"$mux", "$pmux"}:
            width = len(conn["A"])
            return (at(cell, "A", index) +
                    [conn["B"][i] for i in range(index, len(conn["B"]), width)] +
                    conn["S"])
        if kind in {"$pos", "$not", "$and", "$or", "$xor", "$xnor"}:
            return at(cell, "A", index) + at(cell, "B", index)
        return [b for p, direction in cell["port_directions"].items()
                if direction == "input" for b in conn[p]]

    successors = defaultdict(set)
    pending, visited = list(targets), set()
    while pending:
        bit = pending.pop()
        if not isinstance(bit, int) or bit in visited:
            continue
        visited.add(bit)
        for source in dependencies(bit):
            if isinstance(source, int):
                successors[source].add(bit)
                pending.append(source)
    todo = deque(bit for bit in origins if bit in visited)
    queued = set(todo)
    while todo:
        bit = todo.popleft()
        queued.remove(bit)
        for target in successors[bit]:
            updated = origins.get(target, 0) | origins[bit]
            if updated != origins.get(target, 0):
                origins[target] = updated
                if target not in queued:
                    todo.append(target)
                    queued.add(target)
    return {bit: origins.get(bit, 0) for bit in targets}


def _packet_payloads(top: dict, pe: dict, connections: list[dict]) -> tuple[dict[str, list[int]], dict[str, str]]:
    """Identify 64 operand positions without assuming packet width or offset."""
    links = tuple((None, port, [[i] for i in range(len(connections))])
                  for port, data in pe["ports"].items()
                  if data["direction"] == "input" and len(data["bits"]) >= 64)
    targets = [bit for _, port, paths in links for path in paths
               for bit in connections[path[0]][port]]
    origins = _operand_origins(top, targets)
    masks = {"a_data": (1 << 1024) - 1,
             "b_data": ((1 << 1024) - 1) << 1024}
    payloads, axes = {}, {}
    for _, port, paths in links:
        boundary = [[origins[bit] for bit in connections[path[0]][port]]
                    for path in paths]
        hypotheses = []
        for source, mask in masks.items():
            groups = defaultdict(list)
            for row in boundary:
                positions = tuple(i for i, roots in enumerate(row)
                                  if roots and roots & (roots - 1) == 0 and roots & mask)
                if len(positions) == 64 and len({row[i] for i in positions}) == 64:
                    groups[positions].append(row)
            # Exactly sixteen distinct 64-bit source vectors must cover all
            # 1024 operand bits. Shell-only forwarding can make the same
            # vector visible at every hop, rather than only at the boundary.
            # Count source vectors, not the number of visible PE input taps.
            # Metadata and repeated injection rows cannot replace lost bits.
            for positions, rows in groups.items():
                vectors = {tuple(row[i] for i in positions) for row in rows}
                if len(vectors) == 16 and len({bit for row in vectors for bit in row}) == 1024:
                    hypotheses.append((list(positions), source))
        if len(hypotheses) != 1:
            continue
        payloads[port], axes[port] = hypotheses[0]
    return payloads, axes


def _link_payload(pe: dict, output_port: str, positions: list[int]) -> list[int]:
    # A PE may strip sideband metadata from the operand output entirely.
    return list(range(64)) if len(pe["ports"][output_port]["bits"]) == 64 else positions


def inspect_netlist(design: dict) -> dict:
    modules = design["modules"]
    top = modules[TOP]
    reasons = []
    for name, (direction, width) in STREAM_PORTS.items():
        port = top["ports"].get(name)
        if port is None or port["direction"] != direction or len(port["bits"]) != width:
            reasons.append(f"stream port {name} must be {direction}[{width}]")
    if reasons:
        return {"passed": False, "reason": "; ".join(reasons),
                "status": "failed", "method": "yosys_netlist"}
    candidates = []
    for kind in {cell["type"] for cell in top["cells"].values()}:
        instances = [(name, cell) for name, cell in top["cells"].items()
                     if cell["type"] == kind]
        if len(instances) != 256 or kind not in modules:
            continue
        pe = modules[kind]
        ins = [port for port, data in pe["ports"].items()
               if data["direction"] == "input" and len(data["bits"]) >= 64]
        outs = [port for port, data in pe["ports"].items()
                if data["direction"] == "output" and len(data["bits"]) >= 64]
        if len(ins) >= 2 and len(outs) >= 1:
            candidates.append((kind, instances, pe, ins, outs))
    if len(candidates) != 1:
        return {"passed": False, "reason": "expected one 256-instance PE module type",
                "candidate_types": [row[0] for row in candidates]}
    kind, instances, pe, ins, outs = candidates[0]
    connections = [cell["connections"] for _, cell in instances]
    pe_input_bits = {bit for port in pe["ports"].values()
                     if port["direction"] == "input"
                     for bit in port["bits"] if isinstance(bit, int)}
    control_bits = _control_cone(pe)
    pe_data_inputs = pe_input_bits - control_bits
    payloads = {port: list(range(64)) for port in ins}
    axes = {}
    packed = any(len(pe["ports"][port]["bits"]) != 64 for port in ins)
    if packed:
        try:
            payloads, axes = _packet_payloads(top, pe, connections)
        except ValueError as exc:
            return {"passed": False, "reason": str(exc), "pe_module": kind}
        ins = [port for port in ins if port in payloads]
        pe_data_inputs = {pe["ports"][port]["bits"][i]
                         for port in ins for i in payloads[port]}
    meshes = []
    for output_port in outs:
        for input_port in ins:
            positions = payloads[input_port]
            output_positions = _link_payload(pe, output_port, positions)
            if max(output_positions) >= len(pe["ports"][output_port]["bits"]):
                continue
            receivers = {tuple(conn[input_port][i] for i in positions): index
                         for index, conn in enumerate(connections)}
            edges = {index: receivers[tuple(conn[output_port][i] for i in output_positions)]
                     for index, conn in enumerate(connections)
                     if tuple(conn[output_port][i] for i in output_positions) in receivers and
                     receivers[tuple(conn[output_port][i] for i in output_positions)] != index}
            paths = _paths(edges)
            if paths is not None:
                meshes.append((output_port, input_port, paths))
    matching = []
    for i, first in enumerate(meshes):
        for second in meshes[i + 1:]:
            if first[0] == second[0] or first[1] == second[1]:
                continue
            if all(len(set(a) & set(b)) == 1
                   for a in first[2] for b in second[2]):
                matching.append((first, second))
    link_placement = "pe_output"
    if len(matching) == 1:
        first, second = matching[0]
    else:
        shell_meshes = []
        for port in ins:
            # Check the operand wires themselves. Sideband tokens may use a
            # different path, including shared controls; they must not be
            # mistaken for mandatory registered operand bits.
            positions = payloads[port]
            projected_ports = {name: dict(data) for name, data in pe["ports"].items()}
            projected = [dict(conn) for conn in connections]
            for name in [port, *outs]:
                selected = positions if name == port else _link_payload(pe, name, positions)
                if max(selected) >= len(pe["ports"][name]["bits"]):
                    continue
                projected_ports[name]["bits"] = [pe["ports"][name]["bits"][i] for i in selected]
                for original, conn in zip(connections, projected):
                    conn[name] = [original[name][i] for i in selected]
            shell_meshes.extend(_shell_registered_meshes(
                top, projected, [port], {"ports": projected_ports, "cells": pe.get("cells", {})}))
        shell_matching = []
        for i, first_shell in enumerate(shell_meshes):
            for second_shell in shell_meshes[i + 1:]:
                if all(len(set(a) & set(b)) == 1
                       for a in first_shell[1] for b in second_shell[1]):
                    shell_matching.append((first_shell, second_shell))
        if len(shell_matching) != 1:
            return {"passed": False,
                    "reason": "two orthogonal 16x16 registered PE links absent" +
                              ("; packed operand injection must prove 64 distinct A/B bits"
                               if packed else ""),
                    "pe_module": kind, "mesh_candidates": len(meshes),
                    "shell_mesh_candidates": len(shell_meshes)}
        shell_first, shell_second = shell_matching[0]
        paired = []
        used_outputs = set()
        for input_port, paths in (shell_first, shell_second):
            other_operand_bits = {pe["ports"][other]["bits"][i]
                                  for other, _ in (shell_first, shell_second)
                                  if other != input_port for i in payloads[other]}
            output_candidates = []
            for output_port in outs:
                selected = _link_payload(pe, output_port, payloads[input_port])
                if max(selected) >= len(pe["ports"][output_port]["bits"]):
                    continue
                bits = [pe["ports"][output_port]["bits"][i] for i in selected]
                sources = _cone(pe, bits)
                data_sources = sources & pe_data_inputs
                registered_sources = _registered_forward_d_cone(
                    pe, bits, pe_data_inputs)
                input_set = {pe["ports"][input_port]["bits"][i] for i in payloads[input_port]}
                if data_sources == input_set or _zero_gated_operand(pe, input_port, output_port) or \
                        (registered_sources is not None and
                         input_set.issubset(registered_sources) and
                         not other_operand_bits & registered_sources):
                    output_candidates.append(output_port)
            if len(output_candidates) > 1 or (output_candidates and
                                               output_candidates[0] in used_outputs):
                return {"passed": False,
                        "reason": f"PE forwarding output for {input_port} is ambiguous",
                        "pe_module": kind,
                        "forward_output_candidates": output_candidates}
            # The shell may register the PE input directly without routing it
            # through a redundant PE output port. The full ordered D/Q proof
            # in _shell_registered_meshes already establishes every hop.
            output_port = output_candidates[0] if output_candidates else None
            if output_port is not None:
                used_outputs.add(output_port)
            paired.append((output_port, input_port, paths))
        first, second = paired
        link_placement = "tile_shell"
    forwarding = (first, second)
    payloads = {port: payloads[port] for _, port, _ in forwarding}
    axes = {port: axes[port] for port in payloads if port in axes}
    if packed and set(axes.values()) != {"a_data", "b_data"}:
        return {"passed": False, "reason": "packed PE links must carry independent A and B operands",
                "pe_module": kind}
    sum_ports = [port for port in outs if port not in (first[0], second[0]) and
                 len(pe["ports"][port]["bits"]) == 64]
    if len(sum_ports) != 1:
        reasons.append("expected one local 64-bit accumulator output")
    else:
        sum_port = sum_ports[0]
        sum_bits = pe["ports"][sum_port]["bits"]
        influence = _registered_d_cone(pe, sum_bits, modules)
        if influence is None:
            reasons.append("local accumulator output is not registered")
        else:
            for port in (first[1], second[1]):
                data_bits = {pe["ports"][port]["bits"][i] for i in payloads[port]}
                if not data_bits.issubset(influence):
                    reasons.append(f"{port} does not feed local accumulator")
            if not _feedback_on_result_path(pe, sum_bits, modules):
                reasons.append("local accumulator lacks feedback")
            # A submission may place result registers in a reusable bank or
            # store a losslessly compressed result. Trace those modules, but
            # stop at PE output pins. Require a data dependency from every
            # PE; the independent port oracle checks the actual numeric bits.
            storage_modules = {name: body for name, body in modules.items()
                               if name not in (TOP, kind)}
            output_influence = _cone(top, top["ports"]["out_data"]["bits"],
                                     include_registers=True,
                                     modules=storage_modules)
            if any(not (set(conn[sum_port]) & output_influence)
                   for conn in connections):
                reasons.append("at least one PE accumulator does not reach output")
    for output_port, input_port, _ in forwarding:
        if output_port is None:
            # This link was proved entirely in the enclosing shell.
            continue
        input_set = {pe["ports"][input_port]["bits"][i] for i in payloads[input_port]}
        output_bits = [pe["ports"][output_port]["bits"][i]
                       for i in _link_payload(pe, output_port, payloads[input_port])]
        if link_placement == "tile_shell":
            sources = _cone(pe, output_bits)
            registered_sources = _registered_forward_d_cone(
                pe, output_bits, pe_data_inputs)
            if sources & pe_data_inputs != input_set and not _zero_gated_operand(pe, input_port, output_port) and not \
                    (registered_sources is not None and
                     input_set.issubset(registered_sources)):
                reasons.append(f"{input_port} does not exclusively feed {output_port}")
        else:
            sources = _registered_forward_d_cone(
                pe, output_bits, pe_data_inputs)
            if sources is None:
                reasons.append(f"{output_port} forwarding output is not registered")
            elif not input_set.issubset(sources):
                reasons.append(f"{input_port} does not feed {output_port}")
    top_state = _non_pe_state_bits(modules, TOP, kind)
    if top_state > MAX_NON_PE_STATE_BITS:
        reasons.append(
            f"non-PE state exceeds {MAX_NON_PE_STATE_BITS} bits")
    return {"passed": not reasons, "reason": "; ".join(reasons) if reasons else None,
            "pe_module": kind, "pe_instances": 256,
            "mesh_paths": [len(first[2]), len(second[2])],
            "link_register_placement": link_placement,
            "top_state_bits": top_state,
            "operand_payload_positions": payloads,
            "packed_operand_sources": axes,
            "checked_links": [(first[0], first[1]), (second[0], second[1])]}


def _pe_interface_candidates(modules: dict) -> list[str]:
    """Return modules with the minimum externally observable PE interface."""
    candidates = []
    for kind, body in modules.items():
        ins = sum(data["direction"] == "input" and len(data["bits"]) >= 64
                  for data in body.get("ports", {}).values())
        outs = sum(data["direction"] == "output" and len(data["bits"]) >= 64
                   for data in body.get("ports", {}).values())
        if ins < 2 or outs < 1:
            continue
        # With shell forwarding, a PE need only expose its registered result.
        # Filter combinational arithmetic helpers before considering wrapper
        # flattening hypotheses; they are not candidate stateful PEs.
        registered_result = outs >= 3 or any(
            data["direction"] == "output" and len(data["bits"]) == 64 and
            _registered_d_cone(body, data["bits"], modules) is not None
            for data in body.get("ports", {}).values())
        if registered_result:
            candidates.append(kind)
    return sorted(candidates)


def _reachable_instances(modules: dict, parent: str, target: str,
                         active: frozenset[str] = frozenset(),
                         memo: dict[str, int] | None = None) -> int:
    """Count target instances recursively below parent without flattening."""
    if parent in active:
        raise ValueError(f"recursive module hierarchy at {parent}")
    memo = {} if memo is None else memo
    if parent in memo:
        return memo[parent]
    total = 0
    kinds = Counter(cell["type"]
                    for cell in modules[parent].get("cells", {}).values())
    for kind, count in kinds.items():
        if kind == target:
            total += count
        elif kind in modules:
            total += count * _reachable_instances(
                modules, kind, target, active | {parent}, memo)
    memo[parent] = total
    return total


def _yosys_exact_module_selection(name: str) -> str:
    """Build a non-injectable exact module selection for a Yosys script."""
    if re.search(r"[\s;*?\[\]{}]", name):
        raise ValueError(f"unsupported PE module name: {name!r}")
    return f"={name}"


def _mark_static_register_arrays(design: dict) -> int:
    """Select constant-address register arrays for an equivalent FF view.

    Dynamic result stores stay as memories: expanding their decoders is both
    unnecessary for mesh checking and potentially very expensive. Only arrays
    with constant addresses, synchronous writes and asynchronous reads are
    selected. Write enables may vary, just as for individual enabled flops.
    Yosys performs the actual semantics-preserving lowering.
    """
    count = 0
    for module in design["modules"].values():
        ports = defaultdict(list)
        for cell in module.get("cells", {}).values():
            if cell["type"] in {"$mem", "$mem_v2"}:
                cell.setdefault("attributes", {})["ic_bcmk_static_array"] = 0
            if cell["type"] in {"$memwr", "$memwr_v2", "$memrd", "$memrd_v2"}:
                ports[cell["parameters"]["MEMID"].lstrip("\\")].append(cell)
        for name, memory in module.get("memories", {}).items():
            # Never honor a candidate-supplied selection attribute.
            # memory_map -attr constrains memories *with* the attribute;
            # absent attributes are mapped by default, so mark every memory.
            memory.setdefault("attributes", {})["ic_bcmk_static_array"] = 0
            accesses = ports.get(name, [])
            if not accesses or not any(cell["type"].startswith("$memwr")
                                       for cell in accesses):
                continue
            if any(
                any(bit not in ("0", "1") for bit in cell["connections"][pin])
                for cell in accesses for pin in ("ADDR",)
            ) or any(int(cell["parameters"]["CLK_ENABLE"], 2) !=
                     int(cell["type"].startswith("$memwr")) for cell in accesses):
                continue
            memory["attributes"]["ic_bcmk_static_array"] = 1
            count += 1
    return count


def _write_static_array_selection(design: dict, path: Path) -> int:
    count = _mark_static_register_arrays(design)
    if count:
        # Yosys reads these as exact module/object names rather than patterns.
        path.write_text("".join(
            f"{module_name}/{memory_name}\n"
            for module_name, module in design["modules"].items()
            for memory_name, memory in module.get("memories", {}).items()
            if memory["attributes"]["ic_bcmk_static_array"] == 1
        ))
    return count


def _static_register_array_script(checkpoint: Path, output: Path,
                                  selection: Path, count: int) -> str:
    # Selection must cover the preparation passes too: optimizing all memory
    # ports can expand a large dynamic result bank even when memory_map itself
    # excludes it. Recover enabled flops after mapping so their D/Q link is
    # represented like the same register written without an array declaration.
    selected = "a:ic_bcmk_static_array=1"
    # Partial writes to packed slices are often emitted as wide enable muxes.
    # Reduce their repeated/constant bits before merging write ports, otherwise
    # the merge obscures an identity D/Q link behind redundant priority muxes.
    return (f"read_rtlil {checkpoint}; "
            "setattr -set ic_bcmk_static_array 0 */m:* */t:$mem */t:$mem_v2; "
            f"select -set static_arrays -read {selection}; "
            f"select -assert-count {count} @static_arrays; "
            "setattr -set ic_bcmk_static_array 1 @static_arrays; "
            "opt_reduce -fine; opt_expr -mux_bool -fine; "
            f"opt_clean; memory_share -nosat -nowiden {selected}; "
            f"opt_mem {selected}; memory_map -attr ic_bcmk_static_array; "
            f"opt_expr -mux_bool -fine; opt_clean; opt_dff -nosdff; "
            f"opt_clean; write_rtlil {checkpoint}; write_json {output}")


def _inspect_netlist_source(submission: Path, execute) -> dict:
    sources = sources_from_filelist(submission)
    with tempfile.TemporaryDirectory(prefix="ic_bcmk_t10_struct_") as temp:
        output = Path(temp) / "elaborated.json"
        prefix = ("read_verilog -sv " + " ".join(map(str, sources)) +
                  f"; hierarchy -top {TOP}; proc; opt_clean")

        def run_yosys(script: str) -> subprocess.CompletedProcess:
            result = execute(["yosys", "-Q", "-T", "-p", script],
                                    capture_output=True, text=True, timeout=180)
            if result.returncode < 0:
                raise RuntimeError(f"T10 structural Yosys was terminated by signal {-result.returncode}")
            return result

        def elaborate(script: str, checkpoint: Path) -> tuple[dict | None, str | None]:
            script += f"; write_rtlil {checkpoint}; write_json {output}"
            compiled = run_yosys(script)
            if compiled.returncode:
                return None, (compiled.stdout + compiled.stderr)[-4000:]
            design = json.loads(output.read_text())
            selection = Path(temp) / "static_arrays.txt"
            count = _write_static_array_selection(design, selection)
            if count:
                del design
                normalized = run_yosys(
                    _static_register_array_script(checkpoint, output, selection, count))
                if normalized.returncode:
                    return None, (normalized.stdout + normalized.stderr)[-4000:]
                design = json.loads(output.read_text())
            return design, None

        baseline = Path(temp) / "hierarchical.il"
        design, error = elaborate(prefix, baseline)
        if design is None:
            return {"passed": False, "status": "failed",
                    "method": "yosys_netlist",
                    "reason": "Yosys elaboration failed",
                    "yosys_log_tail": error}
        result = inspect_netlist(design)
        if not result["passed"] and result.get("reason") == \
                "expected one 256-instance PE module type":
            # A tile/wrapper hierarchy can group PE instances below the top.
            # Candidate-authored keep_hierarchy attributes must not prevent
            # this evaluator-owned structural view from being constructed.
            # Clear them globally, then protect only the candidate PE module.
            modules = design["modules"]
            interface_candidates = _pe_interface_candidates(modules)
            reachable = {}
            for kind in interface_candidates:
                try:
                    reachable[kind] = _reachable_instances(modules, TOP, kind)
                except ValueError as exc:
                    reachable[kind] = str(exc)
            candidates = [kind for kind in interface_candidates
                          if reachable[kind] == 256]
            # Reuse the already elaborated and normalized hierarchy for every
            # PE hypothesis. Re-reading the SV repeats both frontend work and
            # array conversion; sharing a saved baseline also keeps hypotheses
            # independent of each other's flattening changes.
            del design, modules
            attempts = {}
            passing = []
            for pe_kind in candidates:
                try:
                    selection = _yosys_exact_module_selection(pe_kind)
                except ValueError as exc:
                    attempts[pe_kind] = {"passed": False, "reason": str(exc)}
                    continue
                flattened, flatten_error = elaborate(
                    f"read_rtlil {baseline}; setattr -unset keep_hierarchy; "
                    f"setattr -mod -unset keep_hierarchy; "
                    f"setattr -mod -set keep_hierarchy 1 {selection}; "
                    # Limit flattening to the evaluator's top-level view.
                    # Processing every module would also expand arithmetic
                    # helpers inside the retained PE and can make cone tracing
                    # needlessly large on realistic implementations.
                    f"flatten ={TOP}; opt_clean", Path(temp) / "flattened.il")
                if flattened is None:
                    attempts[pe_kind] = {
                        "passed": False,
                        "reason": "Yosys wrapper flattening failed",
                        "yosys_log_tail": flatten_error,
                    }
                    continue
                attempt = inspect_netlist(flattened)
                attempt["flattened_from_hierarchy"] = True
                attempts[pe_kind] = attempt
                if attempt["passed"]:
                    passing.append(pe_kind)
            if len(passing) == 1:
                result = attempts[passing[0]]
            elif len(candidates) == 1:
                # Preserve the detailed structural reason from the sole
                # plausible 256-instance PE instead of the generic first pass.
                result = attempts[candidates[0]]
            else:
                result["interface_candidates"] = interface_candidates
                result["reachable_instance_counts"] = reachable
                result["hierarchical_candidate_types"] = candidates
                result["flatten_attempts"] = attempts
                if len(passing) > 1:
                    result["reason"] = "multiple 256-instance PE module types pass"
                    result["passing_candidate_types"] = passing
        result["status"] = "qualified" if result["passed"] else "failed"
        result["method"] = "yosys_netlist"
        return result


_READ_VERILOG = re.compile(
    r"read_verilog -sv (?P<sources>.*?)(?=; hierarchy -top )")
_HIERARCHY_TOP = re.compile(
    r";\s*hierarchy\s+-top\s+(?P<top>[A-Za-z_][A-Za-z0-9_$]*)\b")
_MODULE = re.compile(r"^\s*module\s+(?:automatic\s+)?([A-Za-z_][A-Za-z0-9_$]*)\b",
                     re.MULTILINE)
_HEADER_IMPORT = re.compile(r"\s*import\s+[^;]+;")
_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_PARAMETER = re.compile(r"\bparameter\b")
_UNPACKED_PORT = re.compile(
    r"\b[A-Za-z_][A-Za-z0-9_$]*\s*(?:\[[^\]]*\]\s*)+(?=[,)=])")
_PASSIVE_DIRECTIVE = re.compile(
    r"^[ \t]*`(?:timescale[ \t]+[^`\r\n]+|default_nettype[ \t]+[a-z][a-z0-9]*)[ \t]*$",
    re.MULTILINE,
)
SLANG_NETLIST_TIMEOUT_SECONDS = 600


def _module_header_bounds(text: str, declaration: re.Match) -> tuple[int, int]:
    port_start = declaration.end()
    while package_import := _HEADER_IMPORT.match(text, port_start):
        port_start = package_import.end()
    return port_start, text.find(";", port_start)


def _staged_slang_reads(script: str, *, interface_dir: Path) -> str | None:
    """Keep source-level PE identities by loading leaves before their parents.

    Slang's monolithic ``--keep-hierarchy`` elaboration specializes a generated
    leaf once for every hierarchical path.  That is correct elaboration, but
    it hides the fact that 256 generated instances came from one PE module.
    Loading a leaf file before its parent makes the already-loaded leaf an
    external module during parent elaboration, preserving its common identity
    for the structural checker. Packages and multi-module library files remain
    source dependencies of each read, so helpers specialize in their consumer's
    context. A final top-level source may also contain local helper modules,
    provided the requested hierarchy top is explicit; other ambiguous layouts
    retain the conservative monolithic fallback.
    """
    match = _READ_VERILOG.search(script)
    if match is None:
        return None
    try:
        sources = [Path(source) for source in shlex.split(match.group("sources"))]
        modules = []
        declared_names = set()
        top_match = _HIERARCHY_TOP.search(script)
        if top_match is None:
            return None
        hierarchy_top = top_match.group("top")
        for index, source in enumerate(sources):
            text = _COMMENTS.sub("", source.read_text())
            names = _MODULE.findall(text)
            if len(set(names)) != len(names) or declared_names.intersection(names):
                return None
            declared_names.update(names)
            if not names or (len(names) > 1 and index < len(sources) - 1):
                # A source file is a compilation unit, not necessarily one
                # module. Keep packages and collections of arithmetic helpers
                # available without eagerly elaborating their default tops.
                # The same source is supplied intact at each consumer stage.
                if hierarchy_top in names:
                    return None
                modules.append((None, source, True))
                continue
            if len(names) == 1:
                stage_top = names[0]
            elif index == len(sources) - 1 and len(sources) > 1 and \
                    hierarchy_top in names:
                # A conventional top-level source often contains a small
                # helper module beside the actual top.  Rejecting that layout
                # forces Slang to specialize a large generated PE once per
                # hierarchical path, turning a seconds-long structural read
                # into a many-minute, multi-gigabyte elaboration.
                stage_top = hierarchy_top
            else:
                return None
            # Loading a parameterized helper on its own converts it into a
            # default-specialized RTLIL module. Later reads see that external
            # module, which no longer accepts parameter overrides or preserves
            # the original unpacked-array port shape. Keep generic sources
            # with every consumer read instead of pre-elaborating them. This
            # also applies to stateful tiles: their parameters and registers
            # must be elaborated in their parent's context, while a previously
            # loaded PE can retain its common identity across tile instances.
            # The requested design top may itself expose configuration
            # parameters; it has no parent that could override a preloaded
            # default, so elaborate it normally after its PE dependencies.
            parameterized = _PARAMETER.search(text) is not None
            # External RTLIL modules expose packed bit vectors, so a staged
            # read cannot reconstruct an unpacked array port's SV type either.
            # Elaborate those wrappers together with their parents as well.
            declaration = _MODULE.search(text)
            port_start, header_end = _module_header_bounds(text, declaration)
            if header_end < 0:
                return None
            array_ports = _UNPACKED_PORT.search(text, port_start, header_end) is not None
            generic = (stage_top != hierarchy_top and len(names) == 1
                       and (parameterized or array_ports))
            modules.append((stage_top, source, generic))
    except (OSError, ValueError):
        return None
    reads = []
    staged_modules = []
    libraries = [source for _, source, generic in modules if generic]
    for name, source, generic in modules:
        if generic:
            continue
        # Retain helper hierarchy inside the first PE as well. Flattening a
        # large arithmetic helper here can make later cone analysis needlessly
        # expensive; the existing checker already understands retained children.
        keep = "--keep-hierarchy " if reads or libraries else ""
        # Imported RTLIL ports can differ from SV positional declaration order.
        # Re-supply the original declarations and blackbox previously loaded
        # modules for this read only. Slang binds ports from source while the
        # real elaborated bodies and shared module identities remain intact.
        prior_sources = [path for _, path in staged_modules]
        blackboxes = "".join(" --blackboxed-module " + shlex.quote(kind)
                             for kind, _ in staged_modules)
        reads.append("read_slang " + keep + "--top " + name +
                     " --compat=vcs -D SYNTHESIS --ignore-assertions " +
                     " ".join(shlex.quote(str(path))
                              for path in [*libraries, *prior_sources, source]) + blackboxes)
        if source == modules[-1][1]:
            continue
        # Supplying full blackboxed bodies also exports internal loop variables
        # as bogus cell parameters in some Slang versions. Only the original
        # interface declaration is needed to resolve source-level port order.
        text = _COMMENTS.sub("", source.read_text())
        declaration = _MODULE.search(text)
        port_start, end = _module_header_bounds(text, declaration)
        if re.search(r"`[A-Za-z_]", _PASSIVE_DIRECTIVE.sub("", text)):
            return None
        header = text[:end + 1]
        port_header = text[port_start:end]
        if "(" in port_header and not re.search(r"\b(input|output|inout)\b", port_header) \
                and not re.search(r"\(\s*\)", port_header):
            return None
        interface_dir.mkdir(parents=True, exist_ok=True)
        # Preserve compilation-unit state for the source read after the stub.
        trailing_directives = _PASSIVE_DIRECTIVE.findall(text, end + 1)
        stub_text = "\n".join([header, "endmodule", *trailing_directives]) + "\n"
        digest = hashlib.sha256(stub_text.encode()).hexdigest()[:16]
        stub = interface_dir / f"{name}-{digest}.sv"
        stub.write_text(stub_text)
        staged_modules.append((name, stub))
    if not reads or modules[-1][2]:
        return None
    return "; ".join(reads) + script[match.end():]


def inspect(submission):
    command = yosys_command()
    original = subprocess.run
    used_slang = False
    interfaces = tempfile.TemporaryDirectory(prefix="ic_bcmk_t10_interfaces_")

    def run(args, *values, **options):
        nonlocal used_slang
        if args and args[0] == 'yosys' and '-p' in args and \
                _READ_VERILOG.search(args[args.index('-p') + 1]):
            try:
                first = original(args, *values, **options)
            except TimeoutExpired:
                # A supported SV construct may cause pathological native
                # frontend elaboration rather than a clean syntax error.
                # subprocess.run has already terminated that process; retry
                # the same design through the staged Slang frontend.
                first = None
            if first is not None and first.returncode == 0:
                return first
            used_slang = True
            args = list(args)
            index = args.index('-p') + 1
            staged = _staged_slang_reads(args[index], interface_dir=Path(interfaces.name))
            if staged is not None:
                args[index] = staged
            else:
                args[index] = args[index].replace('read_verilog -sv ',
                    'read_slang --keep-hierarchy --top ' + TOP +
                    ' --compat=vcs -D SYNTHESIS --ignore-assertions ', 1)
            args = [*command, *args[1:]]
        if used_slang and args and args[0] in {'yosys', command[0]} and 'timeout' in options:
            # Shared PE elaboration can still leave a large result-storage
            # controller to lower and serialize, then normalize or flatten.
            options['timeout'] = max(options['timeout'], SLANG_NETLIST_TIMEOUT_SECONDS)
        return original(args, *values, **options)

    try:
        result = _inspect_netlist_source(submission, run)
        result['hdl_frontend'] = 'slang' if used_slang else 'builtin'
        result['slang_available'] = True
        return result
    finally:
        interfaces.cleanup()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("submission", type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.submission), indent=2))
