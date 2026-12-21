"""Reject generated clocks and non-rising-edge state in the flattened DUT."""
import json
import subprocess
from common import isolated, SubmissionError
from run_ppa import oss


def check(rtl, trusted, out):
    out.mkdir()
    iface = json.loads((trusted / 'interface_ref.json').read_text())
    top = iface['top_module']
    sources = ' '.join('/rtl/' + p for p in (rtl / 'filelist.f').read_text().split())
    (out / 'clock.ys').write_text(
        f'read_slang --top {top} -I/rtl {sources}\n'
        f'prep -flatten -top {top}\nwrite_json clock.json\n')
    with (out / 'compile.log').open('w') as log:
        try:
            isolated(['--ro-bind', str(oss.resolve()), '/oss', '--ro-bind', str(rtl), '/rtl',
                      '--bind', str(out), '/job'], '/job',
                     ['/oss/bin/yosys', '-Q', '-m', 'slang', '-s', 'clock.ys'],
                     env={'PATH': '/oss/bin:/usr/bin:/bin'}, log=log, timeout=300)
        except subprocess.CalledProcessError:
            if '/rtl/' in (out / 'compile.log').read_text() and 'error:' in (out / 'compile.log').read_text():
                raise SubmissionError('RTL failed clock-domain elaboration')
            raise
    mod = json.loads((out / 'clock.json').read_text())['modules'][top]
    clk = mod['ports']['clk']['bits']
    edges = 0
    for name, cell in mod['cells'].items():
        wires, params = cell['connections'], cell['parameters']
        if 'latch' in cell['type'] or cell['type'] in ('$sr', '$ff'):
            raise SubmissionError('unclocked storage ' + name)
        for port in ('CLK', 'WR_CLK', 'RD_CLK'):
            for i, bit in enumerate(wires.get(port, [])):
                if not (int(params.get(port + '_ENABLE', '1'), 2) >> i) & 1:
                    continue
                if [bit] != clk or not (int(params[port + '_POLARITY'], 2) >> i) & 1:
                    raise SubmissionError('unexpected clock or polarity ' + name)
                edges += 1
    if not edges:
        raise SubmissionError('no clocked state')
    return {'clock': 'clk', 'rising_clock_pins': edges}
