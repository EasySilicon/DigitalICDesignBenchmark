#!/usr/bin/env python3
"""Structural CDC / reset check on the Yosys-elaborated asynchronous_fifo.

Usage: netlist_check.py <rtl_dir> <WIDTH> <DEPTH> <work_dir>

The design is elaborated with Yosys (read_verilog; hierarchy; proc; flatten;
memory_collect -- no logic optimisation) and the bit-level connectivity of the
resulting JSON netlist is analysed.  Checks:

  C1  every flip-flop is clocked directly by wr_clk or rd_clk (rising edge)
  C2  every non-storage flip-flop has an asynchronous, active-low reset to 0
      wired directly to the reset port of its own domain
  C3  every flop bit whose D cone contains a flop of the other domain is a
      first synchroniser stage: D is wired directly (no logic) to exactly one
      source-domain flop output, and its Q feeds exactly one consumer, the D
      pin of a second same-domain flop (again no logic, no other fan-out)
  C4  exactly (log2(DEPTH)+1) pointer bits cross in each direction
  C5  payload crosses only through one memory with one wr_clk write port and
      one read port; write address/data/enable depend only on write-domain
      state, the read address only on read-domain state; read data never
      reaches a write-domain flop or wr_ready
  C6  wr_ready depends only on write-domain flops, rd_valid only on
      read-domain flops (no combinational path from the other domain or from
      any input port: no fall-through)
  C7  storage is exactly DEPTH x WIDTH bits, no latches

Exit status 0 on pass, 1 on violation, 2 on tool failure.  This is a
structural complement to simulation, not a CDC sign-off.
"""
import json
import os
import subprocess
import sys

FF_TYPES = {"$dff", "$dffe", "$adff", "$adffe", "$sdff", "$sdffe", "$sdffce",
            "$dffsr", "$dffsre", "$aldff", "$aldffe"}
LATCH_TYPES = {"$dlatch", "$adlatch", "$dlatchsr", "$sr"}
MEM_TYPES = {"$mem", "$mem_v2"}


def run_yosys(rtl_dir, width, depth, work):
    os.makedirs(work, exist_ok=True)
    files = []
    with open(os.path.join(rtl_dir, "files.f")) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                files.append(os.path.join(rtl_dir, line))
    js = os.path.join(work, "elab.json")
    script = "; ".join(
        ["read_verilog -sv " + f for f in files] + [
            "chparam -set WIDTH %d -set DEPTH %d asynchronous_fifo" % (width, depth),
            "hierarchy -check -top asynchronous_fifo",
            "proc", "flatten", "memory_collect", "opt_clean",
            "check -assert",
            "write_json " + js,
        ])
    res = subprocess.run(["yosys", "-q", "-p", script], text=True,
                         capture_output=True)
    with open(os.path.join(work, "yosys_elab.log"), "w") as fh:
        fh.write(res.stdout + res.stderr)
    if res.returncode != 0:
        print("NETLIST_FAIL yosys elaboration failed:\n" + (res.stdout + res.stderr)[-2000:])
        sys.exit(2)
    return js


def pint(v):
    if isinstance(v, int):
        return v
    return int(v, 2) if v else 0


def main():
    rtl_dir, width, depth, work = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    js = run_yosys(rtl_dir, width, depth, work)
    mod = json.load(open(js))["modules"]["asynchronous_fifo"]
    ports, cells = mod["ports"], mod["cells"]
    errors = []

    def err(msg):
        errors.append(msg)

    port_bit = {}          # bit -> (port name, index) for input ports
    for name, p in ports.items():
        if p["direction"] == "input":
            for i, b in enumerate(p["bits"]):
                port_bit[b] = (name, i)

    # driver of each bit: ("ff", cell, idx) / ("mem", cell, idx) / ("comb", cell)
    driver = {}
    ffs, mems = {}, {}
    for cname, c in cells.items():
        ctype = c["type"]
        if ctype in LATCH_TYPES:
            err("latch cell %s (%s)" % (cname, ctype))
        dirs = c["port_directions"]
        for pname, bits in c["connections"].items():
            if dirs[pname] != "output":
                continue
            for i, b in enumerate(bits):
                if isinstance(b, str):
                    continue
                if ctype in FF_TYPES:
                    driver[b] = ("ff", cname, i)
                elif ctype in MEM_TYPES:
                    driver[b] = ("mem", cname, i)
                else:
                    driver[b] = ("comb", cname)
        if ctype in FF_TYPES:
            ffs[cname] = c
        elif ctype in MEM_TYPES:
            mems[cname] = c

    # fan-out map: bit -> list of (cell, port, idx) / ("port", name, idx)
    fanout = {}
    for cname, c in cells.items():
        dirs = c["port_directions"]
        for pname, bits in c["connections"].items():
            if dirs[pname] != "input":
                continue
            for i, b in enumerate(bits):
                if not isinstance(b, str):
                    fanout.setdefault(b, []).append((cname, pname, i))
    for name, p in ports.items():
        if p["direction"] == "output":
            for i, b in enumerate(p["bits"]):
                if not isinstance(b, str):
                    fanout.setdefault(b, []).append(("<port>", name, i))

    cone_cache = {}

    def cone(bit):
        """Sequential/primary sources in the combinational fan-in of a bit."""
        if isinstance(bit, str):
            return frozenset()
        if bit in cone_cache:
            return cone_cache[bit]
        cone_cache[bit] = frozenset()          # loop guard
        if bit in port_bit:
            res = frozenset([("in",) + port_bit[bit]])
        elif bit not in driver:
            res = frozenset([("undriven", bit)])
        else:
            d = driver[bit]
            if d[0] in ("ff", "mem"):
                res = frozenset([d])
            else:
                c = cells[d[1]]
                acc = set()
                for pname, bits in c["connections"].items():
                    if c["port_directions"][pname] == "input":
                        for b in bits:
                            acc |= cone(b)
                res = frozenset(acc)
        cone_cache[bit] = res
        return res

    # ---- C1 / C2: clock domain and reset of every flop --------------------
    dom = {}
    for cname, c in ffs.items():
        clk = c["connections"]["CLK"][0]
        pb = port_bit.get(clk)
        if pb is None or pb[0] not in ("wr_clk", "rd_clk"):
            err("C1 flop %s not clocked directly by wr_clk/rd_clk" % cname)
            continue
        if pint(c["parameters"].get("CLK_POLARITY", 1)) != 1:
            err("C1 flop %s is not rising-edge" % cname)
        d = "wr" if pb[0] == "wr_clk" else "rd"
        dom[cname] = d
        if c["type"] not in ("$adff", "$adffe"):
            err("C2 flop %s (%s) has no asynchronous reset" % (cname, c["type"]))
            continue
        rb = port_bit.get(c["connections"]["ARST"][0])
        if rb is None or rb[0] != d + "_rst_n":
            err("C2 flop %s reset is not the local %s_rst_n" % (cname, d))
        if pint(c["parameters"].get("ARST_POLARITY", 1)) != 0:
            err("C2 flop %s reset is not active low" % cname)
        if pint(c["parameters"].get("ARST_VALUE", 0)) != 0:
            err("C2 flop %s does not reset to zero" % cname)

    def src_domains(srcs):
        out = set()
        for s in srcs:
            if s[0] == "ff":
                out.add(dom.get(s[1], "?"))
        return out

    # ---- C3 / C4: pointer crossings ---------------------------------------
    crossings = {"wr": 0, "rd": 0}     # keyed by destination domain
    sync_flops = 0
    for cname, c in ffs.items():
        d = dom.get(cname)
        if d is None:
            continue
        other = "rd" if d == "wr" else "wr"
        ctrl = []
        for pn in ("EN", "SRST", "AD", "ALOAD", "SET", "CLR"):
            ctrl += c["connections"].get(pn, [])
        for i, dbit in enumerate(c["connections"]["D"]):
            srcs = cone(dbit) | frozenset().union(*[cone(b) for b in ctrl]) if ctrl else cone(dbit)
            if any(s[0] == "mem" for s in srcs):
                err("C5 flop %s[%d] captures storage read data" % (cname, i))
            if other not in src_domains(srcs):
                continue
            # this bit is the first stage of a crossing
            drv = driver.get(dbit) if not isinstance(dbit, str) else None
            if drv is None or drv[0] != "ff" or dom.get(drv[1]) != other:
                err("C3 crossing into %s[%d] is not a direct flop-to-flop wire "
                    "(combinational logic or multiple sources in the crossing)" % (cname, i))
                continue
            if c["type"] != "$adff":
                err("C3 first-stage flop %s must be a plain async-reset flop (got %s)"
                    % (cname, c["type"]))
            crossings[d] += 1
            q = c["connections"]["Q"][i]
            fo = fanout.get(q, [])
            if len(fo) != 1:
                err("C3 first-stage flop %s[%d] has %d loads (must feed only the "
                    "second stage)" % (cname, i, len(fo)))
                continue
            c2n, c2p, c2i = fo[0]
            c2 = cells.get(c2n)
            if c2 is None or c2n not in ffs or c2p != "D" or dom.get(c2n) != d \
                    or c2["type"] != "$adff":
                err("C3 first-stage flop %s[%d] does not feed a second same-domain "
                    "synchroniser flop directly (load: %s.%s)" % (cname, i, c2n, c2p))
                continue
            sync_flops += 2
    pw = (depth - 1).bit_length() + 1
    for d in ("wr", "rd"):
        if crossings[d] != pw:
            err("C4 expected %d pointer bits crossing into the %s domain, found %d"
                % (pw, d, crossings[d]))

    # ---- C5 / C7: storage ---------------------------------------------------
    if len(mems) != 1:
        err("C5 expected exactly one memory, found %d" % len(mems))
    for mname, m in mems.items():
        p = m["parameters"]
        size, mw = pint(p["SIZE"]), pint(p["WIDTH"])
        if size * mw != depth * width:
            err("C7 storage is %dx%d, expected %dx%d" % (size, mw, depth, width))
        if pint(p["WR_PORTS"]) != 1 or pint(p["RD_PORTS"]) != 1:
            err("C5 storage must have one write and one read port")
        if pint(p.get("RD_CLK_ENABLE", 0)) != 0:
            err("C5 storage read port expected to be asynchronous")
        wclk = port_bit.get(m["connections"]["WR_CLK"][0])
        if wclk is None or wclk[0] != "wr_clk":
            err("C5 storage write port not clocked by wr_clk")
        for pn in ("WR_ADDR", "WR_DATA", "WR_EN"):
            for b in m["connections"][pn]:
                s = cone(b)
                if "rd" in src_domains(s) or any(x[0] == "mem" for x in s) or \
                        any(x[0] == "in" and x[1].startswith("rd_") for x in s):
                    err("C5 storage %s depends on read-domain state" % pn)
                    break
        for b in m["connections"]["RD_ADDR"]:
            s = cone(b)
            if "wr" in src_domains(s) or any(x[0] in ("mem", "in") for x in s):
                err("C5 storage RD_ADDR depends on something other than read-domain flops")
                break
    n_ff_bits = sum(len(c["connections"]["Q"]) for c in ffs.values())
    if n_ff_bits != 6 * pw + 2:
        err("C7 expected %d control flop bits (pointers + synchronisers + 2 flags), found %d"
            % (6 * pw + 2, n_ff_bits))

    # ---- C6: outputs ---------------------------------------------------------
    for b in ports["wr_ready"]["bits"]:
        s = cone(b)
        if src_domains(s) - {"wr"} or any(x[0] != "ff" for x in s):
            err("C6 wr_ready depends on non-write-domain-flop sources: %s" % sorted(map(str, s))[:4])
    for b in ports["rd_valid"]["bits"]:
        s = cone(b)
        if src_domains(s) - {"rd"} or any(x[0] != "ff" for x in s):
            err("C6 rd_valid depends on non-read-domain-flop sources: %s" % sorted(map(str, s))[:4])
    for b in ports["rd_data"]["bits"]:
        s = cone(b)
        if "wr" in src_domains(s) or any(x[0] == "in" for x in s):
            err("C6 rd_data has a path that bypasses the storage")
            break
        if not any(x[0] == "mem" for x in s):
            err("C6 rd_data is not driven from the storage read port")
            break

    if errors:
        for e in errors[:40]:
            print("NETLIST_FAIL " + e)
        return 1
    print("NETLIST_PASS W=%d D=%d flops=%d sync_flops=%d crossing_bits=%d+%d storage_bits=%d"
          % (width, depth, n_ff_bits, sync_flops, crossings["wr"], crossings["rd"],
             depth * width))
    return 0


if __name__ == "__main__":
    sys.exit(main())
