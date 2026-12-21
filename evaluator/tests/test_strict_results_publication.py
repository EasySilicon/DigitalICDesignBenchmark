"""Final summaries are the sole source of current per-model results."""
from collections import Counter
from pathlib import Path
import json
import unittest
import re
import xml.etree.ElementTree as ET

import jsonschema
from evaluator.common.scoring import load_rules, score_functional
from evaluator.tasks.T10.check import stream_cases

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'results'
read = lambda p: json.loads(p.read_text())


class StrictPublicationTest(unittest.TestCase):
    def test_published_views_match_finalized_summaries(self):
        summaries = {p.parent.name: read(p) for p in RESULTS.glob('*/summary.json')}
        for model, summary in summaries.items():
            with self.subTest(model=model):
                self.assertEqual(summary['completed_tasks'], 10)
                self.assertEqual(len(summary['tasks']), 10)
                self.assertEqual({task['score_status'] for task in summary['tasks']}, {'scored'})
        groups = [node for node in ET.parse(RESULTS / 'model-score-leaderboard.svg').iter()
                  if 'data-model' in node.attrib]
        expected = sorted(summaries, key=lambda model: -summaries[model]['weighted_display_score'])
        chart_models = [model for model in expected if model != 'gpt-6.1-terra']
        self.assertEqual([node.attrib['data-model'] for node in groups], chart_models)
        for node in groups:
            summary = summaries[node.attrib['data-model']]
            labels = [part.strip() for part in node.itertext() if part.strip()]
            self.assertEqual(labels[-1], f"{summary['weighted_display_score']:.2f}")
            self.assertNotIn('None', ''.join(labels))
            self.assertAlmostEqual(float(node.attrib['data-score']), summary['weighted_display_score'], places=10)
            self.assertEqual(node.attrib['data-status'], 'complete')
        comparison = (RESULTS / 'model-score-comparison.md').read_text()
        t10_row = next(line for line in comparison.splitlines()
                       if line.startswith('| T10 |') and len(line.split('|')) > 10)
        self.assertRegex(t10_row, r'^\| T10 \| \d+% \|(?: \d+\.\d{2} \|)+$')
        for rel in ('README.md', 'README.zh-CN.md'):
            readme = (ROOT / rel).read_text()
            self.assertIn('results/model-score-leaderboard.svg', readme)
            self.assertIn('results/model-score-comparison.md', readme)
        overview = (RESULTS / 'README.md').read_text()
        published = re.findall(r'^\| [^|]+ \| \[summary\.json\]\(([^)]+)\) \| (\d+\.\d{6}) \|$',
                               overview, re.MULTILINE)
        self.assertEqual(published, [(f'{model}/summary.json',
                                      f"{summaries[model]['weighted_display_score']:.6f}")
                                    for model in expected])

    def test_strict_scores_recompute_from_final_counts_inside_summary(self):
        rules = load_rules()
        checked = []
        for path in RESULTS.glob('*/summary.json'):
            summary = read(path)
            jsonschema.validate(summary, read(RESULTS / 'result.schema.json'))
            task = summary['tasks'][-1]
            if task['functional_groups'] is None:
                self.assertEqual(path.parent.name, 'deepseek-flash')
                self.assertEqual(task['functional_total'], 0)
                continue
            checked.append(path.parent.name)
            basic, edges, items = score_functional('T10', task['functional_groups'], rules)
            self.assertAlmostEqual(task['functional_total'], basic + edges)
            self.assertEqual(task['score_items'], items)
            if not task['full_functional_pass']:
                self.assertEqual((task['ppa_score'], task['time_score']), (0, 0))
        published = {p.parent.name for p in RESULTS.glob('*/summary.json')}
        self.assertEqual(set(checked), published - {'deepseek-flash'})
        for name in ['gpt-6-astra', 'gpt-6.1-sol', 'gpt-6-sol', 'kimi-k3.1-pro',
                     'claude-fable-5.2', 'gpt-6.2-astra']:
            self.assertEqual(read(RESULTS / name / 'summary.json')['tasks'][-1]['functional_total'], 50)
        self.assertAlmostEqual(read(RESULTS / 'claude-sonnet-5.5/summary.json')['tasks'][-1]['functional_total'], 48.43556579258209)
        self.assertAlmostEqual(read(RESULTS / 'claude-opus-5.5/summary.json')['tasks'][-1]['functional_total'], 49.240255138199856)

    def test_current_inventory_describes_acceptance_without_replay_history(self):
        inventory = read(RESULTS / 't10-strict-functional-retest-20261106.json')
        self.assertEqual(inventory['numerical_profile'], 'exact-dot-v1')
        self.assertFalse(inventory['numerical_precision_relaxed'])
        cases, _ = stream_cases(inventory['seed'])
        self.assertEqual(len(cases), inventory['scored_stream_cases'])
        counts = Counter(c.group for c in cases)
        counts['MM-PROTO'] += inventory['runtime_reset_probes']
        self.assertEqual(dict(counts), inventory['group_case_counts'])
        self.assertNotIn('models', inventory)
        self.assertNotIn('previous_results_backup', inventory)

    def test_token_totals_preserve_complete_and_partial_final_counters(self):
        usage = read(RESULTS / 'token-usage.json')
        self.assertEqual(usage['schema_version'], 2)
        records = {row['model']: row for row in usage['models']}
        self.assertEqual(len(records), len(usage['models']))
        self.assertLessEqual({path.parent.name for path in RESULTS.glob('*/summary.json')}, set(records))

        miss = 'cache_miss_plus_output_tokens'
        total = 'total_tokens'
        self.assertEqual(records['kimi-k3.1-pro']['reasoning_effort'], 'max')
        self.assertEqual((records['kimi-k3.1-pro'][miss], records['kimi-k3.1-pro'][total]),
                         (4311211, 405087147))
        self.assertEqual((records['claude-opus-5.5'][miss], records['claude-opus-5.5'][total]),
                         (2693748, 126636800))
        self.assertEqual((records['claude-sonnet-5.5'][miss], records['claude-sonnet-5.5'][total]),
                         (1898021, 126323951))
        self.assertEqual((records['claude-fable-5.2'][miss], records['claude-fable-5.2'][total]),
                         (7459160, 102366910))
        self.assertEqual((records['gemini-4-carbon'][miss], records['gemini-4-carbon'][total]),
                         (7972789, 165781252))
        self.assertEqual((records['gemini-4-neon'][miss], records['gemini-4-neon'][total]),
                         (6369978, 158630704))
        astra = records['gpt-6.2-astra']
        self.assertEqual(astra[f'known_{miss}'], 2849062)
        self.assertEqual(astra[f'known_{total}'], 127316134)
        self.assertEqual([row['task_id'] for row in astra['tasks'] if row[total] is None], ['T08'])

        flash1017 = records['deepseek-v4.1-flash-1017']
        self.assertEqual(flash1017['incomplete_usage_tasks'], ['T03', 'T09'])
        self.assertEqual((flash1017[miss], flash1017[total]), (2765652, 248083156))

        for name, model in records.items():
            with self.subTest(model=name):
                tasks = model['tasks']
                self.assertEqual([row['task_id'] for row in tasks], [f'T{i:02}' for i in range(1, 11)])
                expected_keys = {'task_id', miss, total}
                if 'legacy_cli_tokens' in model:
                    expected_keys.add('legacy_cli_tokens')
                    self.assertEqual(model['legacy_cli_tokens'], sum(row['legacy_cli_tokens'] for row in tasks))
                for row in tasks:
                    self.assertEqual(set(row), expected_keys)
                    if row[miss] is not None and row[total] is not None:
                        self.assertLessEqual(row[miss], row[total])
                for metric in (miss, total):
                    known = [row[metric] for row in tasks if row[metric] is not None]
                    for value in known:
                        self.assertIs(type(value), int)
                        self.assertGreaterEqual(value, 0)
                    if len(known) == len(tasks):
                        self.assertEqual(model[metric], sum(known))
                        self.assertNotIn(f'known_{metric}', model)
                    else:
                        self.assertIsNone(model[metric])
                        if known:
                            self.assertEqual(model[f'known_{metric}'], sum(known))
                        else:
                            self.assertNotIn(f'known_{metric}', model)
