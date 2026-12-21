import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from benchmark.runner import candidate_ppa, public_eda
from benchmark.runner.public_eda import copy_common_synthesis_maps
from benchmark.runner.adapters import AdapterRuntime
from benchmark.runner.container import docker_command
from benchmark.runner.config import load_config
from benchmark.tests.test_runner_config import valid_config
import yaml


class PublicEdaTests(unittest.TestCase):
    def test_t09_constraints_match_the_independent_physical_flow(self):
        from evaluator.physical.route import constraint_text
        self.assertEqual(candidate_ppa.constraints('T09', 'rv32i_five_stage_cpu'),
            constraint_text('rv32i_five_stage_cpu', ('clk',), 1000, .2))

    def test_t10_settings_match_actual_candidate_single_pe_flow(self):
        import evaluator.physical.T10.route as physical
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            submission = root / 'submission'
            (submission / 'rtl').mkdir(parents=True)
            source = submission / 'rtl/pe.sv'
            source.write_text('module pe(input clk, rst_n); endmodule\n')
            (submission / 'rtl/files.f').write_text('pe.sv\n')
            proof = root / 'structure.json'
            proof.write_text('{}\n')
            item = dict(model='public-test', pe='pe', submission=submission,
                        source_sha256='a' * 64, structure=physical.artifact(proof))
            with patch.object(physical.subprocess, 'check_output', return_value='test-version\n'):
                physical.run_seed(item, 11, root / 'work', root / 'orfs',
                                  'baseline', prepare_only=True, allow_swap=True)
            seed = root / 'work/public-test/seed11'
            sdc, hook = seed / 'constraint.sdc', seed / 'clock_layers.tcl'
            self.assertEqual(candidate_ppa.constraints('T10', 'pe'), sdc.read_text())
            expected = dict(line.removeprefix('export ').split(' = ', 1)
                            for line in (seed / 'config.mk').read_text().splitlines())
            actual = dict(line.removeprefix('export ').split(' = ', 1)
                          for line in candidate_ppa.configuration('T10', 'pe', [source], sdc, hook).splitlines())
            for key, value in expected.items():
                if key not in ('GRT_SEED', 'OR_SEED'):
                    self.assertEqual(actual[key], value, key)
            self.assertEqual(actual['SYNTH_HDL_FRONTEND'], 'slang')

    def test_kit_has_public_assets_only_and_is_relocatable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, orfs = root / 'repo', root / 'orfs'
            for name in ['benchmark/runner/candidate_ppa.py', 'benchmark/runner/t08_candidate_ppa.py',
                         'vendor/lambdapdk_fakeram7/model.v',
                         'evaluator/physical/T08/sram_libmap.txt',
                         'evaluator/physical/T08/sram_map.v',
                         'evaluator/physical/T08/sram_stub.v', 'evaluator/physical/slang_frontend.py',
                         'evaluator/physical/yosys_slang.py', 'vendor/asap7/allowed.lib',
                         'evaluator/reference/T09/answer.sv', 'evaluator/hidden/T09/t09_timing_tb.sv']:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if name.endswith('.py'):
                    path.write_bytes((public_eda.ROOT / name).read_bytes())
                else:
                    path.write_text('public' if 'reference' not in name else 'answer')
            for name in ['Makefile', 'scripts/synth.tcl', 'util/gen.py',
                         'platforms/common/lcu_kogge_stone.v', 'designs/private/answer.v',
                         'results/private/answer.v', 'reports/private/answer.rpt']:
                path = orfs / 'flow' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture')
            for task in ('T08', 'T09', 'T10'):
                trial = root / task
                (trial / 'workspace').mkdir(parents=True)
                (trial / 'workspace/PROMPT.md').write_text('task\n')
                with patch.object(public_eda, 'ROOT', source):
                    kit = public_eda.prepare_public_eda(trial, orfs, task)
                self.assertTrue((kit / 'asap7/allowed.lib').exists())
                self.assertFalse(any(kit.rglob('answer*')))
                self.assertFalse(any(kit.rglob('SKILL.md')))
                if task == 'T08':
                    self.assertTrue((kit/'lambdapdk_fakeram7/model.v').is_file())
                    self.assertTrue((kit/'sram_map.v').is_file())
                    self.assertIn('/opt/t08_eda', (trial/'workspace/PROMPT.md').read_text())
                else:
                    self.assertEqual(json.loads((kit / 'task.json').read_text())['task'], task)
                    self.check_kit_synthesis(kit, task)
                for name in ('agent_home','empty_skills','tmp'):
                    (trial/name).mkdir()
                config_path=root/'runner.yaml'
                config_path.write_text(yaml.safe_dump(valid_config(root)))
                cmd=docker_command(load_config(config_path),trial,AdapterRuntime('true'),'test',cpus=16,memory_gib=40)
                mount = '/opt/t08_eda' if task == 'T08' else '/opt/benchmark_eda'
                self.assertIn(f'{kit}:{mount}:ro', cmd)
                if task == 'T10':
                    self.assertIn('--top YOUR_PE_MODULE', (trial / 'workspace/PROMPT.md').read_text())
                if task != 'T08':
                    self.assertIn('existing task deadline', (trial / 'workspace/EDA_TOOLS.md').read_text())

    def check_kit_synthesis(self, kit, task):
        # Exercise the actual tool imports without exposing the host evaluator.
        script = '''
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path.cwd()))
import ppa
workspace = Path('../workspace').resolve()
ppa.Path = lambda path: workspace if path == '/workspace' else Path(path)
args = [sys.argv[1], '--output', str(workspace / 'run'), '--stage', 'synth']
if sys.argv[1] == 'T10':
    args += ['--top', 'pe']
with patch.object(ppa, 'sources', return_value=[]), patch('shutil.which', return_value='tool'), patch('subprocess.run') as run:
    run.return_value.returncode = 0
    run.return_value.stdout = 'Read SystemVerilog sources'
    sys.exit(ppa.main(args))
'''
        run = subprocess.run([sys.executable, '-I', '-c', script, task], cwd=kit,
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads((kit.parent / 'workspace/run/result.json').read_text())
        self.assertEqual(result['status'], 'completed')

    def test_filelist_cannot_escape_candidate_rtl(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'rtl').mkdir()
            (root / 'outside.sv').write_text('module outside; endmodule')
            for entry in ('../outside.sv', str(root / 'outside.sv'), '-f secret.f'):
                (root / 'rtl/files.f').write_text(entry + '\n')
                with self.assertRaises(ValueError):
                    candidate_ppa.sources(root)

    def test_common_synthesis_map_is_included_without_designs(self):
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                orfs, kit = root / 'orfs', root / 'kit'
                source = orfs / 'flow/platforms/common/lcu_kogge_stone.v'
                source.parent.mkdir(parents=True)
                source.write_text('module public_map; endmodule\n')
                copy_common_synthesis_maps(kit, orfs)
                target = kit / 'flow/platforms/common/lcu_kogge_stone.v'
                self.assertEqual(source.read_bytes(), target.read_bytes())
                self.assertFalse((kit / 'flow/designs').exists())
                copy_common_synthesis_maps(kit, orfs)
                target.write_text('different\n')
                with self.assertRaises(ValueError):
                    copy_common_synthesis_maps(kit, orfs)

    def test_common_synthesis_map_missing_or_symlink_is_rejected(self):
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                orfs, kit = root / 'orfs', root / 'kit'
                with self.assertRaises(ValueError):
                    copy_common_synthesis_maps(kit, orfs)
                source = orfs / 'flow/platforms/common/lcu_kogge_stone.v'
                source.parent.mkdir(parents=True)
                source.symlink_to('/etc/passwd')
                with self.assertRaises(ValueError):
                    copy_common_synthesis_maps(kit, orfs)


if __name__ == '__main__':
    unittest.main()
