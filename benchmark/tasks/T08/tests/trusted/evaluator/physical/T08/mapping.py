"""Qualify mapped T08 SRAMs against the functional and stress workloads."""
import json
import shutil
import sys

from evaluator.physical.budget import save
from evaluator.physical.T08.sram import prepare, contract, sha256, validated_mapping


def qualify_mapping(submission, output, execute):
    mapped = output / 'mapped'
    prepare(submission, mapped)
    for module, stage in (('evaluator.tasks.T08.check', 'mapped_functional'), ('evaluator.tasks.T08.stress', 'mapped_stress')):
        execute(stage, [sys.executable, '-m', module, str(mapped), '--output', str(output / (stage + '.json'))], 2400)
    func = json.loads((output / 'mapped_functional.json').read_text())
    stress = json.loads((output / 'mapped_stress.json').read_text())
    if not func.get('full_functional_pass') or not stress.get('full_pass') or stress.get('passed_count') != 270:
        raise RuntimeError('SRAM-mapped RTL failed functional replay; attribution required')
    (mapped / 'evidence').mkdir()
    names = ('mapped_functional.json', 'mapped_stress.json')
    for name in names:
        shutil.copy2(output / name, mapped / 'evidence' / name)
    save(mapped / 'qualification.json', {'mapped_netlist_sha256': sha256(mapped / 'rtl/mapped.v'),
        'contract_sha256': contract()['contract_sha256'], 'functional_passes': 111, 'stress_passes': 270,
        'evidence_sha256': {'evidence/' + name: sha256(mapped / 'evidence' / name) for name in names}})
    validated_mapping(submission, mapped)
    return mapped
