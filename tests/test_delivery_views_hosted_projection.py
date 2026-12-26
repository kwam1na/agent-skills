"""Hosted snapshot proofs; shared JSON fixtures also bind the hosted validator.

The operator ruled on 2026-11-20 that the hosted page shows what the local live view shows, from the same record, with
no privacy redactions: the one rule kept is that no credential or configured secret value is ever published. These
tests hold the snapshot to the local page's own cut and to that one rule, and pin the withdrawn rule's absence.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator

from agent_skills.validate import sentence_text
from tests.delivery_views_fixtures import render, config, block
from tests.quiet_git import quieten

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures/delivery-views/hosted'
_spec = importlib.util.spec_from_file_location('public_projection', render.__file__.replace('render.py', 'public_projection.py'))
public = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(public)
_hosted_spec = importlib.util.spec_from_file_location('hosted_for_projection', render.__file__.replace('render.py', 'hosted.py'))
hosted = importlib.util.module_from_spec(_hosted_spec)
_hosted_spec.loader.exec_module(hosted)

FORGE = config(forges=[{'name': 'GitHub', 'repository': 'example/app',
                        'pullUrl': 'https://github.com/{repository}/pull/{number}',
                        'commitUrl': 'https://github.com/{repository}/commit/{sha}'}])
FILE_FORGE = config(forges=[{**FORGE['forges'][0], 'fileUrl': 'https://github.com/{repository}/blob/{sha}/{path}#L{line}'}])
SIBLING = 'https://deliveries.example.com/d/' + 'e' * 64
MERGE_NONCE = '0123456789abcdef' * 2


def source():
    doc = {'state': {'planned': [], 'queue': [{'subject': 'APP-1', 'title': '</script><b>Work</b>', 'lane': 'one',
                           'stage': 'queued', 'head': 'a' * 40, 'runId': 'run-1'}]}}
    doc['state']['meta'] = {'headline': 'Delivery', 'updatedAt': '2026-11-15T00:00:00Z'}
    doc['journal'] = [{'id': 1, 'at': '2026-11-15T00:00:00Z', 'kind': 'review.round', 'lane': 'one',
                       'subject': 'APP-1', 'data': {'round': 1, 'startedAt': '2026-11-15T00:00:00Z',
                       'finishedAt': '2026-11-15T00:00:00Z',
                       'verdicts': {'lens.security': 'changes'}, 'findings': {'P0': 0, 'P1': 1, 'P2': 0, 'P3': 0}}}]
    runs = {'run-1': {'runId': 'run-1', 'roundDetail': [{'round': 1, 'candidateRef': 'a' * 40,
             'at': '2026-11-15T00:00:00Z', 'outcome': 'changes', 'detailsUnavailable': True,
             'verdicts': {'lens.security': 'changes'}, 'findings': {'P0': 0, 'P1': 1, 'P2': 0, 'P3': 0},
             'raised': [{'id': 'f1', 'severity': 'P1', 'lens': 'lens.security', 'summary': '<img onerror=x>',
                         'state': 'unresolved'}], 'briefs': {'lens.security': {'brief': {'text': 'The brief'}}}}]},
             'unrelated': {'runId': 'unrelated', 'status': 'not named by the record'}}
    return doc, runs


def full_record():
    """A record on an integration base with the facts, prose, paths, evidence and blocks the local page draws."""
    base = ROOT / 'tests/fixtures/delivery-views/line-map/integration'
    doc = json.loads((base / 'document.json').read_text(encoding='utf-8'))
    last = doc['journal'][-1]
    doc['journal'].append({'id': last['id'] + 1, 'at': last['at'], 'kind': 'decision.recorded', 'lane': None,
                           'subject': None, 'because': [last['id']],
                           'data': {'text': 'Keep the suite under tests/suite-budget.json',
                                    'why': 'Measured with --output=/Users/operator/work/.orchestration/wait.json'}})
    # A lane's authorized base merge, as the state tool journals it, with the nonce its merge commit carries.
    doc['journal'].append({'id': last['id'] + 2, 'at': last['at'], 'kind': 'base.merge.authorized', 'lane': 'one',
                           'subject': doc['state']['queue'][0]['subject'],
                           'data': {'reviewed': 'a' * 40, 'baseCommits': ['b' * 40], 'token': MERGE_NONCE}})
    doc['state']['finish'] = [{'id': 'suite', 'text': 'Suite passes under scripts/run-tests.py', 'met': False}]
    doc['state']['siblings'] = [{'name': 'web', 'link': SIBLING, 'addedAt': last['at']}]
    plan = render.plan_block(json.loads((ROOT / 'tests/fixtures/delivery-views/line-map/plan-review/plan.json')
                                        .read_text(encoding='utf-8')))
    needs = {'running': True, 'at': last['at'], 'staleAfter': '2099-01-01T00:00:00Z',
             'items': [{'holding': True, 'source': 'lead-wait.json in the record', 'clears': 'the lead is watching',
                        'text': 'Start it: python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py '
                                'lead-wait --output=/tmp/wait.json'}]}
    files = {'at': last['at'], 'lanes': {}, 'files': {}, 'more': 0}
    runs = {'run-1': {'runId': 'run-1', 'roundDetail': [{'round': 1, 'candidateRef': 'a' * 40,
                      'at': last['at'], 'outcome': 'changes', 'verdicts': {'lens.security': 'changes'},
                      'findings': {'P0': 0, 'P1': 1, 'P2': 0, 'P3': 0},
                      'raised': [{'id': 'f1', 'severity': 'P1', 'lens': 'lens.security',
                                  'summary': 'Pin it in tests/test_a.py', 'state': 'unresolved'}],
                      'briefs': {'lens.security': {'brief': {'text': 'Read docs/plans/approved.md first'},
                                                   'result': {'text': 'Raised one finding'}}}}]}}
    for item in doc['state']['queue'][:1]:
        item['runId'] = 'run-1'
    return doc, runs, plan, needs, files


def project_full(**kw):
    doc, runs, plan, needs, files = full_record()
    return public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs, files=files, **kw)


class PrivateRetrospectiveProjectionTests(unittest.TestCase):
    def test_local_and_hosted_pages_and_archive_ignore_study_meters_attestation_and_draft(self):
        import contextlib
        import runpy
        from types import SimpleNamespace

        data = runpy.run_path(str(ROOT / "tests/fixtures/model-selection/retrospective.py"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "shop"
        study, attempts = data["setup"](root)
        tool = data["tool"]()
        self.enterContext(contextlib.chdir(root))
        self.enterContext(mock.patch.object(tool.rehearse, "dashboard_installation", return_value={"profile": "fixture"}))
        self.enterContext(mock.patch.object(tool.pairing, "terminal", return_value=True))
        reader = tool.Reader(tool.arguments([data["DELIVERY"], "--study", ".git/fixture/study.json", "--frozen",
                                             str(ROOT / "docs/plans/model-selection/pilot")]))
        flow = tool.flow
        state = reader.record()
        delivery = data["DELIVERY"]
        cfg = SimpleNamespace(main=root, root=root, work=".orchestration", delivery=delivery,
                              flow_raw={"cleanup": {"archive": str(root / "kept")}}, state=state,
                              flow_log=root / ".orchestration/flow-log", raw={"lanes": {}, "stories": {}},
                              effective_ownership=lambda _: {}, stories=[], delivery_path=Path(delivery + ".json"))
        self.enterContext(mock.patch.object(flow, "archive_plan_review", return_value=None))

        def shared():
            doc = tool.document(state, delivery)
            cut = public.project(doc, {}, config(), source_fingerprint="8" * 64)
            page = render.render_line_map(cut["document"], cut["runs"], config(), theme_key="hosted", history=None)
            local = render.render_line_map(doc, {}, config(), theme_key="local", history="history.html")
            (state / "line-map.html").write_text(local, encoding="utf-8")
            archive, _ = flow.archive_delivery(cfg)
            files = {str(p.relative_to(archive)): p.read_bytes() for p in archive.rglob("*") if p.is_file()}
            self.assertIn("state/line-map.html", files)
            for public_bytes in (public.encode(cut), page.encode(), files["state/line-map.html"]):
                self.assertIn(b"remaining credit", public_bytes)
            return {**files, "outbound": public.encode(cut), "hosted.html": page.encode()}

        before = shared()
        risk, usage = "private-risk-marker", 18314724
        study["cohort"]["risk"] = risk
        for outcome in study["outcomes"]:
            outcome["risk"] = risk
        data["write"](reader.args.study, study)
        attempts[-1]["receipt"]["usage"]["value"] = usage
        data["write"](root / ".git/model-observations/v1.json", dict(schemaVersion="model-observations/1", attempts=attempts))
        reader.save("audit", "economy", reader.read()["sourceRevision"])
        reader.save("save", "economy", reader.read()["sourceRevision"])
        view = tool.compare(reader.read(), {})
        self.assertEqual(view["draft"]["preferences"]["intelligence"], "economy")
        expected = tool.describe(view)
        for marker in (risk, str(usage), "Private draft", "Consider Economy", view["sourceRevision"]):
            self.assertIn(marker, expected)
            self.assertNotIn(marker.encode(), b"\n".join(before.values()))
        self.assertEqual(before, shared())
        tool.observer.record("purge", "consultation")
        self.assertIsNone(reader.read()["report"]["comparison"]["recommendation"])
        self.assertEqual(before, shared())


class PrivateDecisionProjectionTests(unittest.TestCase):
    def test_a_confirmed_answer_leaves_only_progress_in_the_exact_cut_and_rendered_page(self):
        from tests import test_run_delivery_questions as questions
        state = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        sentinels = questions.progress_with_receipt(self, state)
        doc = questions.state_tool.show(state)
        published = public.encode(public.project(doc, {}, FORGE, source_fingerprint="1" * 64))
        page = render.render_line_map(doc, {}, FORGE, theme_key="private", history=None).encode()
        for cut in (public.encode(doc), published, page):
            self.assertIn(b"Public progress for the operator", cut)
            self.assertIn(b"question.answered", cut)
            for marker in sentinels:
                self.assertNotIn(marker.encode(), cut)


class ProjectionTests(unittest.TestCase):
    def test_close_and_supervisor_needs_leave_their_machine_details_on_the_local_page(self):
        from tests.test_run_delivery import load_tool

        producer = load_tool('local_close_notices')
        doc, runs = source()
        doc['state']['queue'][0]['stage'] = 'merged'
        doc['state']['lanes'] = []
        since = '2026-11-15T00:02:00Z'
        private = 'LOCAL-NOTICE-MUST-NOT-TRAVEL'
        public_row = dict(kind='laneOutside', who='operator', subject='APP-1', holding=True,
                          source='tests/refunds.py:34', text='Review tests/refunds.py:34 before closing.',
                          clears='the owner confirms https://example.org/Users/help')
        for root in (f'/home/{private}/work', f'/Users/{private}/My Projects/shop', rf'C:\Users\{private}\Shop',
                     rf'D:\Users/{private}\project', rf'\\server\home\{private}\shop'):
            folder = root + '/.orchestration/lead'
            stub, log = folder + '/friction.md', folder + '/supervisor.serve.log'
            close = dict(holding=True, source=producer.COMPOUNDING_SOURCE, who='lead', since=since, kind='compounding',
                         text=f'The compound-learning decision: write up the friction stub {stub} (the supervisor '
                              'writes it once nothing else holds the close), run compound-learning on it, and record '
                              'its decision with lead-compound',
                         clears='lead-compound --required --ref REF, or --not-required --why TEXT', fields=dict(stub=stub))
            stopped = dict(holding=True, source="the supervisor's serve", kind='flapping', who='lead', since=since,
                           text=f"The supervisor's serve won't stay up; its log is {log}",
                           clears='the serve staying up', fields=dict(name='serve', log=log))
            with mock.patch.object(producer.sys, 'path', producer.sys.path.copy()):
                current = producer.say_needs(mock.Mock(release=ROOT), doc, [close, stopped])
            for shape in ('current', 'shared', 'legacy', 'stale', 'clipped'):
                with self.subTest(root=root, shape=shape):
                    items = copy.deepcopy(current)
                    if shape == 'legacy':
                        items = [{key: row[key] for key in ('source', 'text', 'holding', 'clears')} for row in items]
                    if shape == 'shared':
                        for row in items:
                            row.update(scope='delivery', seat='north', source=folder, clears=folder)
                            for key in render.NEED_WORDINGS:
                                row[key] = dict(headline=stub, why=log, who='North lead' if key == 'saidAll' else 'Lead',
                                                clears=folder)
                    if shape == 'clipped':
                        for row in items:
                            row['text'] = row['text'].replace(folder, folder + '/very-long-name' * 48)
                    written = dict(spec=render.NEEDS_SPEC, running=shape != 'legacy', at=since,
                                   staleAfter=since if shape == 'stale' else '2099-01-01T00:00:00Z', items=items + [public_row])
                    with tempfile.TemporaryDirectory() as state:
                        (Path(state) / render.NEEDS_FILE).write_text(json.dumps(written))
                        needs = render.read_needs_block(Path(state))
                    before = copy.deepcopy(needs)
                    cut = public.project(doc, runs, config(), source_fingerprint='1' * 64, needs=needs)
                    self.assertEqual(needs, before)
                    self.assertIn(private, json.dumps(needs))
                    if shape == 'clipped':
                        self.assertTrue(all(row['text'].endswith('…') for row in needs['items'][:2]))
                    for marker in (private, 'friction.md', 'supervisor.serve.log', '.orchestration/lead'):
                        self.assertNotIn(marker.encode(), public.encode(cut))
                    decision, recovery, kept = cut['needs']['items']
                    self.assertEqual(kept, public_row)
                    self.assertEqual(cut['needs'].get('staleAfter'), needs.get('staleAfter'))
                    for item, kind in ((decision, 'compounding'), (recovery, 'flapping')):
                        self.assertEqual((item['kind'], item['who'], item['holding']), (kind, 'lead', True))
                        self.assertTrue(item['said']['headline'])
                        self.assertTrue(item['said']['clears'])
                        if shape != 'legacy':
                            self.assertEqual(item['since'], since)
                        if shape == 'shared':
                            self.assertEqual((item['scope'], item['seat']), ('delivery', 'north'))
                            self.assertEqual([item[key]['who'] for key in ('said', 'saidAll', 'saidRole')],
                                             ['Lead', 'North lead', 'Lead'])
                    self.assertIn('lesson', decision['said']['headline'].lower())
                    self.assertIn('Before closing', decision['said']['why'])
                    self.assertIn('record', decision['clears'].lower())
                    self.assertIn('lead', decision['text'].lower())
                    self.assertIn('supervisor', recovery['text'].lower())
                    if shape != 'shared':
                        self.assertIn('merge queue', recovery['said']['headline'].lower())
                    public.validate(cut)

    def test_private_diagnostics_cannot_move_to_another_attention_field(self):
        private = 'KEEP-LOCAL-ONLY'
        for root in (f'/home/{private}', f'/Users/{private}', rf'C:\Users\{private}', rf'\\server\share\{private}'):
            path = root + '/work/.orchestration/lead/error.log'
            rows = [dict(who='operator', kind='question', holding=False, source='journal entry 6',
                         text='Confirm the totals', clears='the operator replies', subject='APP-1',
                         blocker=dict(subject='APP-2', state=path, lane=path),
                         **{name: dict(headline='Confirm the totals', why=path, who=path, clears=path)
                            for name in render.NEED_WORDINGS}),
                    dict(holding=True, who='lead', kind='healthFailed', source=path, text=f'Failed with {path}',
                         clears=path, state=path, lane=path, subject=path, scope=path, seat=path, since=path),
                    dict(holding=True, source='compound-learning', text=path, clears=path, since=path)]
            needs = dict(running=False, at='2026-11-15T00:02:00Z', summary=path, summaryAll=path, items=rows,
                         words=dict(heading=path, age=path, holding=path))
            cut = self.project(needs=needs)
            self.assertNotIn(private.encode(), public.encode(cut))
            request, health, decision = cut['needs']['items']
            self.assertEqual((request['kind'], request['who'], request['subject'], request['holding']),
                             ('question', 'operator', 'APP-1', False))
            self.assertEqual(request['text'], 'Confirm the totals')
            self.assertEqual(request['blocker']['subject'], 'APP-2')
            self.assertEqual((health['kind'], health['who'], health['holding']), ('healthFailed', 'lead', True))
            self.assertTrue(health['text'])
            self.assertNotIn('since', decision)
            public.validate(cut)

        question = dict(who='operator', kind='question', holding=False, source='tests/receipts.py:42',
                        text='Confirm the totals', clears='the operator replies',
                        said=dict(headline='Confirm the totals', who='You', why='pid 84625197'),
                        saidAll=dict(headline='Confirm the totals', who='North', why=r'\\server\share\UNC-ONLY\run'),
                        saidRole=dict(headline='Confirm the totals', who='Operator', why='--out=/srv/ARG-ONLY/results'))
        cut = self.project(needs=dict(items=[question]))
        for marker in ('84625197', 'UNC-ONLY', 'ARG-ONLY'):
            self.assertNotIn(marker.encode(), public.encode(cut))
        kept, = cut['needs']['items']
        self.assertEqual((kept['who'], kept['text'], kept['source']), ('operator', 'Confirm the totals', 'tests/receipts.py:42'))
        self.assertEqual([kept[key]['who'] for key in ('said', 'saidAll', 'saidRole')], ['You', 'North', 'Operator'])

    def test_rooted_arguments_are_private_but_public_output_examples_and_links_stay_readable(self):
        original = full_record()[3]['items'][0]
        for argument in ('--output=/tmp/wait.json', '--output /tmp/wait.json', '--output="/tmp/wait.json"',
                         "--output '/tmp/wait.json'", '"--output=/tmp/wait.json"', '--output=/tmp/status.json',
                         '--output "/tmp/wait.json".', '--output="/tmp/example.json" --help',
                         '--after 12 --output /tmp/wait.json', '--output=/tmp/wait.json).',
                         "--output='/tmp/example.json', then wait", '--output /tmp/status.json; continue',
                         '--output\t"/tmp/status.json"', '--output tests/fixtures/wait.json',
                         '--output "tests/Shared Work/wait.json"', '--output https://docs.example.org/wait.json',
                         '--output="https://docs.example.org/Users/help"', '--help https://docs.example.org/Users/help'):
            with self.subTest(public=argument):
                example = dict(original, text=original['text'].replace('--output=/tmp/wait.json', argument))
                self.assertEqual(self.project(needs=dict(items=[example]))['needs']['items'], [example])
        for words in ('lead-wait --output=/tmp/wait.json',
                      original['text'].replace('lead-wait', '--delivery SHOP-1 lead-wait --follow --after=12'),
                      original['text'].replace('lead-wait', '--delivery SHOP-1 lead-wait --after 12')):
            example = dict(original, text=words)
            self.assertEqual(self.project(needs=dict(items=[example]))['needs']['items'], [example])
        # A public output file cannot make a private argument earlier in the same command public.
        for command in ('--delivery /Users/PRIVATE-CHECKOUT/work lead-wait',
                        'lead-wait --after=/Users/PRIVATE-CHECKOUT/work'):
            with self.subTest(command=command):
                example = dict(original, text=original['text'].replace('lead-wait', command))
                cut = self.project(needs=dict(items=[example]))
                self.assertNotIn(b'PRIVATE-CHECKOUT', public.encode(cut))
        for path in ('/PRIVATE-CHECKOUT.json', '/Shared Work/PRIVATE-CHECKOUT/wait.json'):
            for separator in (' ', '\t', '='):
                for quote in ('', '"', "'"):
                    argument = f'--output{separator}{quote}{path}{quote}'
                    with self.subTest(rooted=argument):
                        example = dict(original, text=original['text'].replace('--output=/tmp/wait.json', argument))
                        cut = self.project(needs=dict(items=[example]))
                        self.assertNotIn(b'PRIVATE-CHECKOUT', public.encode(cut))
        question = dict(kind='question', who='operator', text='Confirm the totals')
        for flag in ('-C', '"-C"', "'-C'"):
            with self.subTest(flag=flag):
                private = dict(question, said=dict(why=f"git {flag} '/Shared Work/PRIVATE-CHECKOUT' status"))
                relative = dict(question, said=dict(why=f"git {flag} 'tests/Shared Work' status"))
                cut = self.project(needs=dict(items=[private, relative]))
                self.assertNotIn(b'PRIVATE-CHECKOUT', public.encode(cut))
                request, example = cut['needs']['items']
                self.assertEqual((request['who'], request['text']), ('operator', 'Confirm the totals'))
                self.assertEqual(example, relative)
        for private in ('--output=/builds/PRIVATE-CHECKOUT/run/log.json', 'trace:/builds/PRIVATE-CHECKOUT/log',
                        'log=/data/PRIVATE-CHECKOUT/check.log', 'trace:/PRIVATE-CHECKOUT', '--log=/PRIVATE-CHECKOUT',
                        '--output=/tmp/wait.json --log=/tmp/PRIVATE-CHECKOUT.log', '--output=/home/PRIVATE-CHECKOUT',
                        '--output=/tmp/PRIVATE-CHECKOUT.json',
                        '--output=/tmp/tmp.PRIVATE-CHECKOUT/wait.json', '--output /tmp/tmp.PRIVATE-CHECKOUT/wait.json',
                        '--output=/tmp/v2,PRIVATE-CHECKOUT/folder', '--output=/tmp/wait.json!/PRIVATE-CHECKOUT',
                        '--output=/tmp/wait.json;/tmp/PRIVATE-CHECKOUT', '--output=/tmp/wait.json)./PRIVATE-CHECKOUT',
                        '--output=/tmp/wait.json./PRIVATE-CHECKOUT', '--output=/tmp/wait.json,PRIVATE-CHECKOUT',
                        '--output="/tmp/wait.json"/PRIVATE-CHECKOUT', '--output "/tmp/wait.json PRIVATE-CHECKOUT/file"',
                        '--output=/tmp/wait.json"PRIVATE-CHECKOUT"', '"--output=/tmp/wait.json"/PRIVATE-CHECKOUT',
                        '--output="/tmp/PRIVATE-CHECKOUT/wait.json"',
                        '--output="/ Shared Work/PRIVATE-CHECKOUT/wait.json"',
                        '--output /tmp/wait.json --log=/builds/PRIVATE-CHECKOUT/run/log.json'):
            with self.subTest(private=private):
                example = dict(original, text=original['text'].replace('--output=/tmp/wait.json', private))
                notice = dict(kind='question', who='operator', text='Confirm the totals', said=dict(why=private))
                cut = self.project(needs=dict(items=[example, notice]))
                self.assertNotIn(b'PRIVATE-CHECKOUT', public.encode(cut))
                self.assertEqual(cut['needs']['items'][1]['text'], 'Confirm the totals')
        for words in ('--output=/tmp/wait.json', 'other --output /tmp/wait.json', 'Review --output="/tmp/status.json".',
                      'other lead-wait --output=/tmp/example.json',
                      'lead-wait --log=/tmp/wait.json', 'lead-wait --output=/home/wait.json',
                      'unrelated-lead-wait --output=/tmp/wait.json', 'lead-wait --output=/tmp/wait.json/extra'):
            with self.subTest(unrelated=words):
                cut = self.project(needs=dict(items=[dict(original, text=words)]))
                self.assertNotIn('/', cut['needs']['items'][0]['text'])

    def test_a_failed_health_check_keeps_its_action_without_the_runners_truncated_output(self):
        from tests.test_run_delivery import load_tool

        producer = load_tool('failed_health_notice')
        doc, runs = source()
        doc['state']['lanes'] = []
        since = '2026-11-15T00:02:00Z'
        # The supervisor retains the final 300 characters. The root has already disappeared.
        output = '/Users/' + 'PRIVATE-CHECKOUT/checkout/pytest.log'.ljust(300, '!')
        detail = output[-300:]
        self.assertTrue(detail.startswith('PRIVATE-CHECKOUT'))
        item = dict(kind='healthFailed', source='fullHealth', who='lead', holding=True, since=since,
                    text=f'fullHealth failed at aabbccddee: {detail}. It runs again at a later base head.',
                    clears='a pass at a later base head, or lead-resolve full-health --why TEXT',
                    fields=dict(head='a' * 40, detail=detail))
        with mock.patch.object(producer.sys, 'path', producer.sys.path.copy()):
            current, = producer.say_needs(mock.Mock(release=ROOT), doc, [item])
        self.assertIn('PRIVATE-CHECKOUT', current['said']['why'])
        current.update(saidRole=dict(current['said'], who='Lead'), saidAll=dict(current['said'], who='North lead'))
        legacy = {key: current[key] for key in ('source', 'text', 'clears', 'holding')}
        flaky = dict(legacy, text="fullHealth failed at aabbccddee, only on known flakes. See tests/billing.py:7.",
                     holding=False, clears='a fullHealth pass at a later base head')
        needs = dict(items=[current, legacy, flaky])
        before = copy.deepcopy(needs)
        cut = public.project(doc, runs, config(), source_fingerprint='1' * 64, needs=needs)
        self.assertEqual(needs, before)
        self.assertNotIn(b'PRIVATE-CHECKOUT', public.encode(cut))
        now, prior, unchanged = cut['needs']['items']
        self.assertEqual(unchanged, flaky)
        self.assertEqual(now['since'], since)
        self.assertEqual(now['saidAll']['who'], 'North lead')
        for row in (now, prior):
            self.assertEqual((row['kind'], row['who'], row['holding']), ('healthFailed', 'lead', True))
            self.assertIn('failed', row['said']['headline'])
            self.assertIn('lead', row['said']['why'])
            self.assertIn('later', row['clears'])
            self.assertIn('resolv', row['clears'])
        public.validate(cut)

    def test_legacy_attention_can_have_only_the_producers_source_or_words(self):
        path = '/Users/PRIVATE-SOURCE/work'
        needs = dict(items=[
            dict(text=f'The compound-learning decision: write up the friction stub {path}/friction.md'),
            dict(source='compound-learning', text=f'Review {path}/friction.md'),
            dict(source="the supervisor's collab", holding=True, saidRole=dict(why=path)),
            dict(text=f"The supervisor's messaging won't stay up; its log is {path}/supervisor.messaging.log"),
            dict(kind='blocker', source='.orchestration/PRIVATE-SOURCE/report', holding=True, who='lead',
                 text='Resolve the failed refund check.', clears='the refund check passes'),
        ])
        cut = self.project(needs=needs)
        self.assertNotIn(b'PRIVATE-SOURCE', public.encode(cut))
        close, source_only, sync, messages, blocker = cut['needs']['items']
        self.assertEqual(source_only, close)
        self.assertIn('lesson', source_only['said']['headline'])
        self.assertEqual([item['kind'] for item in (close, sync, messages)], ['compounding', 'flapping', 'flapping'])
        self.assertTrue(all(item['holding'] and item['who'] == 'lead' for item in (close, sync, messages)))
        self.assertIn('sync', sync['saidRole']['headline'].lower())
        self.assertIn('message delivery', messages['text'].lower())
        self.assertEqual(blocker['text'], needs['items'][-1]['text'])
        self.assertEqual(blocker['clears'], needs['items'][-1]['clears'])

    def test_a_running_suite_publishes_its_status_without_the_local_owner_file_or_process(self):
        private = 'owner-MUST-STAY-LOCAL'
        pid = '975318642'
        paths = [f'/home/{private}/suite/s7/owner.json', f'/Users/{private}/work/suite/s8/owner.json',
                 rf'C:\Users\{private}\suite\s9\owner.json', rf'C:\Users/{private}/work\suite/s1/owner.json',
                 rf'\\server\share\{private}\suite\s3\owner.json']
        public_row = dict(holding=True, source='tests/account.spec.ts:12', text='Rerun the account test',
                          clears='the check passes', who='lead')
        for path in paths:
            for legacy, stale in ((False, False), (True, True)):
                with self.subTest(path=path, legacy=legacy):
                    row = dict(holding=False, source=path, clears='the run ends',
                               text=f'lead-suite running at abcdef1234 since 2026-11-15T00:02:00Z (pid {pid})'
                                    '; it holds nothing, and the merge queue runs beside its checkout')
                    if not legacy:
                        row.update(kind='suiteRunning', who='lead', since='2026-11-15T00:02:00Z',
                                   **{name: {'headline': f'local {path}', 'why': f'pid {pid}'}
                                      for name in ('said', 'saidRole', 'saidAll')})
                    needs = dict(running=True, at='2026-11-15T00:03:00Z',
                                 staleAfter='2026-11-16T00:00:00Z' if stale else '2099-01-01T00:00:00Z',
                                 items=[row, public_row])
                    with tempfile.TemporaryDirectory() as folder:
                        written = dict(spec=render.NEEDS_SPEC, **needs)
                        (Path(folder) / render.NEEDS_FILE).write_text(json.dumps(written))
                        needs = render.read_needs_block(Path(folder))
                    self.assertEqual(needs['items'][0], row)
                    before = copy.deepcopy(needs)
                    cut = self.project(needs=needs)
                    self.assertEqual(needs, before)
                    self.assertEqual(cut['needs']['staleAfter'], needs['staleAfter'])
                    safe, kept = cut['needs']['items']
                    self.assertEqual(kept, public_row)
                    self.assertEqual((safe['kind'], safe['who'], safe['holding'], safe['clears']),
                                     ('suiteRunning', 'lead', False, 'the run ends'))
                    if not legacy:
                        self.assertEqual(safe['since'], '2026-11-15T00:02:00Z')
                    self.assertIn('suite', safe['text'])
                    self.assertIn('lead', safe['text'])
                    self.assertIn('holds nothing', safe['text'])
                    for forbidden in (private, pid, 'owner.json', 'pid ', path):
                        self.assertNotIn(forbidden.encode(), public.encode(cut))
                    public.validate(cut)
        for needs in (None, {'unreadable': True}, {'items': []}):
            self.assertEqual(self.project(needs=needs)['needs'], needs)
        for partial in [dict(source=path) for path in paths] + [dict(text=f'lead-suite running (pid {pid})')]:
            for row in (partial, {'kind': 'suiteRunning', **partial}):
                cut = self.project(needs={'running': False, 'items': [row]})
                self.assertEqual(cut['needs']['items'][0]['source'], 'lead-suite')
                self.assertNotIn(private.encode(), public.encode(cut))
                self.assertNotIn(pid.encode(), public.encode(cut))
        cut = self.project(needs={'items': [{'kind': 'suiteRunning', 'since': paths[1]}]})
        self.assertEqual(cut['needs']['items'][0]['source'], 'lead-suite')
        self.assertNotIn('since', cut['needs']['items'][0])
        self.assertNotIn(private.encode(), public.encode(cut))
        blockers = [dict(holding=True, source='tests/suite/fixture/owner.json', text='Check the fixture.'),
                    dict(who='operator', text='lead-suite running requires approval', source='tests/suite.md')]
        self.assertEqual(self.project(needs={'items': blockers})['needs']['items'], blockers)

    def test_outcome_labels_never_draw_from_local_attempts_or_sibling_read_links(self):
        from tests.delivery_views_page.sibling_outcomes import BOUNDARIES, linked_lines, mark_outcomes
        from tests.test_run_delivery import load_tool

        tool = load_tool('delivery_for_sibling_titles')
        doc, runs, plan, needs, files = full_record()
        doc['journal'][-2]['data']['text'] = 'Keep the totals from commit 1a2b3c4d.'
        for legacy in (False, True):
            previous = None
            for marker in ('fabc1234', 'cbad9876'):
                link = 'https://delivery.example.invalid/d/' + 'e' * 32 + marker * 4
                doc['state']['siblings'][0]['link'] = link
                wording, lines, frozen = linked_lines(tool, link, plan['plan']['updated'])
                expected = [s.replace(link, 'web') for s in wording]
                for index, (size, _) in enumerate(BOUNDARIES, start=6):
                    self.assertEqual(len(wording[index]), 600)
                    visible = link if size == 600 else link[:599 - size]
                    self.assertTrue(wording[index].endswith(visible + ('…' if size > 600 else '')))
                    expected[index] = wording[index].replace(visible, 'web')
                self.assertEqual([line['text'] for line in lines], wording)
                for line in lines:
                    self.assertNotIn('https://', line['label'])
                    self.assertNotIn(marker, line['label'])
                if legacy:
                    lines = copy.deepcopy(frozen)
                lines[3]['label'] = 'Confirm totals'
                plan['plan']['finish'] = lines
                plan['plan']['approved']['snapshot']['finish'] = frozen
                mark_outcomes(doc, lines)
                runs['run-1']['models'] = {'attempts': [{'criterion': 'PRIVATE-CRITERION-' + marker}]}
                original = copy.deepcopy((doc, plan, runs))
                cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs, files=files)
                self.assertEqual((doc, plan, runs), original)
                for forbidden in (marker, 'PRIVATE-CRITERION', link[:45], 'e' * 16, link[-30:], '/d/ee'):
                    self.assertNotIn(forbidden.encode(), public.encode(cut))
                self.assertEqual(cut['links']['commits']['1a2b3c4d'], 'https://github.com/example/app/commit/1a2b3c4d')
                shared = cut['plan']['plan']
                spoken = json.dumps(cut['document']['story']['beats'], ensure_ascii=False)
                self.assertGreater(len(expected[1]), 80)
                self.assertEqual([line['text'] for line in cut['document']['state']['finish']], expected)
                for source in (shared, shared['approved']['snapshot']):
                    self.assertEqual([line['text'] for line in source['finish']], expected)
                    self.assertEqual([line['label'] for line in source['finish'][4:6]],
                                     ['Confirm the refund before … delivery', 'Confirm the refund before … collection'])
                    for line, word in zip(source['finish'], ('refunds', 'invoices', 'receipts')):
                        self.assertIn(word, line['label'])
                    self.assertTrue(all(len(line['label']) <= 80 for line in source['finish']))
                marks = [entry['data'] for entry in cut['document']['journal'] if entry['kind'] == 'finish.met']
                for line, mark in zip(shared['finish'], marks, strict=True):
                    self.assertIn(line['label'], spoken)
                    self.assertEqual(mark['evidence'], f'Passed “{line["label"]}” on a phone.')
                self.assertEqual(shared['finish'][3]['label'], 'Confirm totals')
                if previous is not None:
                    self.assertEqual(shared, previous)
                previous = shared

    def test_a_clipped_sibling_after_a_public_link_matches_only_the_private_address(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes
        from tests.test_run_delivery import load_tool

        tool = load_tool('delivery_for_adjacent_links')
        doc, runs, plan, _, _ = full_record()
        at = plan['plan']['updated']
        path = 'https://example.org/d/'
        shared = '11223344'
        link = path + shared + 'a' * 56
        doc['state']['siblings'] = [dict(name='web', link=link, addedAt=at),
                                    dict(name='shop', link=path + shared + 'b' * 56, addedAt=at)]
        before = ('[source](https://billing.example.com)[report](', 'https://billing.example.com,',
                  'https://billing.example.com/?redirect=')
        texts, expected = [], []
        for length in range(1, 64):
            lead = before[length % len(before)]
            prefix = 'Check ' + '9' * (599 - len('Check  ' + lead + path) - length) + ' ' + lead
            text = tool.plan_line(prefix + link + ')')
            self.assertEqual(text, prefix + link[:len(path) + length] + '…')
            texts.append(text)
            expected.append(prefix + ('the sibling…' if length <= len(shared) else 'web…'))
        texts.append(before[0] + link + '), then continue.')
        expected.append(before[0] + 'web), then continue.')
        titles = ['See https://docs.example.org/guide…', 'See https://example.org/d/00abc123…',
                  'Confirm invoices … example.org/', 'Confirm invoices … https://example.org/',
                  'Confirm invoices … https://example.org/…', 'Check … delivery', f'Confirm … {link}, then continue.']
        rows = [dict(line, at=at) for line in tool.drafted_finish(texts + ['Check invoices.'] * len(titles))]
        for line, title in zip(rows[-len(titles):], titles, strict=True):
            line['label'] = title
        plan['plan']['finish'] = rows
        plan['plan']['approved']['snapshot']['finish'] = copy.deepcopy(rows)
        mark_outcomes(doc, rows)
        cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan)
        visible = [title.replace(link, 'web') for title in titles]
        for source in (cut['plan']['plan'], cut['plan']['plan']['approved']['snapshot']):
            self.assertEqual([line['label'] for line in source['finish'][-len(titles):]], visible)
            self.assertEqual([line['text'] for line in source['finish'][:len(texts)]], expected)
        self.assertEqual([line['text'] for line in cut['document']['state']['finish'][:len(texts)]], expected)
        self.assertEqual([entry['data']['evidence'] for entry in cut['document']['journal'][-len(titles):]],
                         [f'Passed “{title}” on a phone.' for title in visible])
        self.assertNotIn(shared.encode(), public.encode(cut))

    def test_old_private_excerpts_in_confirmation_stay_private_even_without_a_readable_plan(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes

        doc, runs, plan, _, _ = full_record()
        identifier = '0435eff11072ebccb664459a10592cabca762aa5e4740bb9771ae8ed07a31f37'
        link = 'https://delivery.example.invalid/d/' + identifier
        doc['state']['siblings'][0]['link'] = link
        lines, quotes = [], []
        # The old writer dropped one final period and spliced the last 31 characters into repeated titles.
        endings = ['...', ':', '', ').', '…', '/help', '/d/abc', '#details', '?query', 'added', '[next]', '-next',
                   '#confirmation-and-review', '?view=warehouse-payments', '?view=merchant-payments',
                   'added-to-the-main-ledger']
        # The continuation can leave a single identifier character. Seven can already look like a commit.
        endings.extend('/?#'[size % 3] + 'x' * (30 - size) for size in range(1, 31))
        for index, ending in enumerate(endings, 1):
            start = f'Check reports. Confirm invoice {index} on '
            text = start + link + ending
            tail = text.removesuffix('.')[-31:]
            label = start + '… ' + tail
            lines.append(dict(id=f'finish-{index}', text=text, label=label, at=plan['plan']['updated'],
                              covers=dict(criteria=[], proofs=[])))
            quotes.append(start + '… web' + ending.removesuffix('.'))
        plan['plan']['finish'] = lines
        plan['plan']['approved']['snapshot']['finish'] = copy.deepcopy(lines)
        mark_outcomes(doc, lines)
        doc['journal'][-1]['data']['evidence'] += ' See commit 1a2b3c4d.'
        for block in (plan, None, {'absent': 'docs/plan.md'}, {'unreadable': 'plan.json at finish'}):
            with self.subTest(plan=next(iter(block or {}), None)):
                record = copy.deepcopy(doc)
                if block is None:
                    # The confirmation can outlive the original wording too.
                    for line in record['state']['finish']:
                        line['text'] = 'The current wording.'
                cut = public.project(record, runs, FORGE, source_fingerprint='1' * 64, plan=block)
                if block is plan:
                    shared = cut['plan']['plan']
                    labels = [line['text'].replace(link, 'web') for line in lines]
                    for source in (shared, shared['approved']['snapshot']):
                        self.assertEqual([line['label'] for line in source['finish']], labels)
                    activity = ' '.join(beat['words']['line'] for beat in cut['document']['story']['beats']
                                        if beat['kind'] == 'finish.met')
                    for label in labels:
                        self.assertIn(label, activity)
                else:
                    labels = quotes
                expected = [f'Passed “{title}” on a phone.' for title in labels]
                expected[-1] += ' See commit 1a2b3c4d.'
                self.assertEqual([entry['data']['evidence'] for entry in cut['document']['journal'][-len(lines):]], expected)
                self.assertEqual(cut['links']['commits']['1a2b3c4d'], 'https://github.com/example/app/commit/1a2b3c4d')
                self.assertNotIn(identifier[-7:], cut['links']['commits'])
                self.assertNotIn(identifier[-8:], cut['links']['commits'])
                encoded = public.encode(cut)
                self.assertNotIn(identifier[-7:].encode(), encoded)
                self.assertFalse(any(identifier[i:i + 8].encode() in encoded for i in range(len(identifier) - 7)))

    def test_numbered_and_trimmed_legacy_titles_keep_each_confirmation_with_its_own_outcome(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes
        from tests.test_run_delivery import load_tool

        tool = load_tool('delivery_for_numbered_titles')
        doc, runs, plan, _, _ = full_record()
        link = SIBLING[:-64] + 'ab743820' * 8
        doc['state']['siblings'][0]['link'] = link
        drafts, historical = [], []
        # Old names shared a prefix and the last 31 characters. A number could trim the ending again.
        for task, size in (('Audit invoices', 31), ('Audit old invoices', 29), ('Audit final invoices', 27)):
            start = f'Compare the reports. {task} for '
            title = start + '… ' + link[-31:]
            for month, number in (('August', ''), ('September', ' (2)')):
                name = title[:75] + number if number else title
                self.assertEqual(len(name.split(' … ')[1].split(' ')[0]), size if number else 31)
                drafts.append(dict(text=start + month + ' from ' + link, label=name))
                historical.append(start + '… web' + number)
        for month in ('May', 'June'):
            start = f'Check reports. Confirm {month} on '
            text = start + link + ' .'
            name = start + '… ' + text.removesuffix('.')[-31:]
            self.assertTrue(name.endswith(link[-30:] + ' '))
            drafts.append(dict(text=text, label=name))
            historical.append(start + '… web')
        for index, line in enumerate(drafts):
            line.update(id=f'finish-{index}', at=plan['plan']['updated'], covers=dict(criteria=[], proofs=[]))
        final = tool.named_finish(drafts)
        self.assertTrue(final[-1]['label'].endswith(link[-30:]))
        plan['plan']['finish'] = final
        plan['plan']['approved']['snapshot']['finish'] = drafts
        mark_outcomes(doc, final)
        for line, event in zip(final[-2:], doc['journal'][-2:], strict=True):
            event['data']['evidence'] = f'Passed {line["label"]} on a phone.'
        for block in (plan, None):
            with self.subTest(plan=bool(block)):
                cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=block)
                expected = historical
                if block:
                    expected = [line['text'].replace(link, 'web') for line in final]
                    shared = cut['plan']['plan']
                    for source in (shared, shared['approved']['snapshot']):
                        self.assertEqual([line['label'] for line in source['finish']], expected)
                    activity = ' '.join(beat['words']['line'] for beat in cut['document']['story']['beats']
                                        if beat['kind'] == 'finish.met')
                    for title in expected:
                        self.assertIn(title, activity)
                marks = {e['data']['finish']: e['data']['evidence'] for e in cut['document']['journal']
                         if e['kind'] == 'finish.met'}
                for line, title in zip(final, expected, strict=True):
                    quote = title if line['text'].endswith(' .') else f'“{title}”'
                    self.assertEqual(marks[line['id']], f'Passed {quote} on a phone.')
                self.assertNotIn(link[-30:], cut['links']['commits'])
                self.assertNotIn(link[-20:-12].encode(), public.encode(cut))

        # The September line later became October and lost its ordinal. Its existing confirmation
        # still quotes the longer approved title. Older events can carry just one identifier.
        revised = copy.deepcopy(final[:2])
        revised[1]['text'] = revised[1]['text'].replace('September', 'October')
        revised[1]['label'] = revised[1]['label'].removesuffix(' (2)')
        plan['plan']['finish'] = revised
        plan['plan']['approved']['snapshot']['finish'] = drafts[:2][::-1]
        mark_outcomes(doc, revised)
        august, september = doc['journal'][-2:]
        del august['data']['finish']
        september['subject'] = None
        september['data']['evidence'] = f'Passed “{drafts[1]["label"]}” on a phone.'
        for block in (plan, None):
            with self.subTest(revised=bool(block)):
                cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=block)
                expected = historical[:2]
                if block:
                    shared = cut['plan']['plan']
                    expected = [line['text'].replace(link, 'web') for line in drafts[:2]]
                    self.assertEqual([line['label'] for line in shared['approved']['snapshot']['finish']], expected[::-1])
                    self.assertEqual(shared['finish'][1]['label'], revised[1]['text'].replace(link, 'web'))
                self.assertEqual([event['data']['evidence'] for event in cut['document']['journal'][-2:]],
                                 [f'Passed “{title}” on a phone.' for title in expected])
                self.assertNotIn(link[-20:-12].encode(), public.encode(cut))

    def test_ambiguous_history_uses_a_neutral_name_and_keeps_an_unrelated_public_route(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes

        doc, runs, _, _, _ = full_record()
        query = '?view=orders-and-confirmations'
        links = [SIBLING[:-64] + char * 63 + '7' for char in ('1', '2')]
        doc['state']['siblings'] = [dict(name=name, link=link, addedAt=doc['journal'][-1]['at'])
                                    for name, link in zip(('web', 'shop'), links)]
        lines = [dict(id=f'finish-{n}', text='Check the orders from ' + link + query,
                      label='Check the orders … ' + (link + query)[-31:]) for n, link in enumerate(links)]
        lines.append(dict(id='route', text='Check refunds.', label='Open … /checkout/orders/charges/refund'))
        # A public page can have the very same ending as both private addresses.
        lines.append(dict(id='orders', text='Read the public page at /reports/7' + query,
                          label='Read the public page … 7' + query))
        mark_outcomes(doc, lines)
        cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
        self.assertEqual([entry['data']['evidence'] for entry in cut['document']['journal'][-len(lines):]],
                         [f'Passed “Check the orders … the sibling{query}” on a phone.'] * 2 +
                         ['Passed “Open … /checkout/orders/charges/refund” on a phone.',
                          f'Passed “Read the public page … 7{query}” on a phone.'])

    def test_short_public_routes_and_real_revisions_survive_a_similar_sibling_identifier(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes
        from tests.test_run_delivery import load_tool

        tool = load_tool('delivery_for_public_routes')
        doc, runs, plan, _, _ = full_record()
        common = 'A cashier can confirm the order and keep the receipt available after payment under branch code ' + 'B' * 34
        titles = ['Pay … /checkout', 'Leave … /exit', 'Start … /e4start', 'Check … d/exit', 'Read revision … 1a2b3c4d']
        routes = ['/checkout', '/cancel', '/dashboard/checkout/confirm-subscription',
                  '/dashboard/checkout/confirm-registration', '/dashboard/checkout/confirm-reservation .',
                  '/dashboard/checkout/confirm-reservation/']
        wording = [common + ' ' + route for route in routes] + ['Check the order.'] * len(titles)
        lines = [dict(line, at=plan['plan']['updated']) for line in tool.named_finish(tool.drafted_finish(wording))]
        for line, title in zip(lines[len(routes):], titles, strict=True):
            line['label'] = title
        expected = [line['label'] for line in lines]
        self.assertTrue(expected[0].endswith(' … /checkout'))
        self.assertTrue(expected[1].endswith(' … /cancel'))
        self.assertTrue(expected[2].endswith(' … d/checkout/confirm-subscription'))
        self.assertTrue(expected[3].endswith(' … d/checkout/confirm-registration'))
        self.assertTrue(expected[4].endswith(' … d/checkout/confirm-reservation'))
        self.assertTrue(expected[5].endswith(' … d/checkout/confirm-reservation/'))
        plan['plan']['finish'] = lines
        plan['plan']['approved']['snapshot']['finish'] = copy.deepcopy(lines)
        mark_outcomes(doc, lines)
        for first, last in (('c4', '0'), ('e4', '0'), ('94', 'd'), ('94', '5')):
            doc['state']['siblings'][0]['link'] = SIBLING[:-64] + first + '0' * 61 + last
            for block in (plan, None):
                with self.subTest(first=first, last=last, plan=bool(block)):
                    cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=block)
                    if block:
                        shared = cut['plan']['plan']
                        for source in (shared, shared['approved']['snapshot']):
                            self.assertEqual([line['label'] for line in source['finish']], expected)
                    self.assertEqual([entry['data']['evidence'] for entry in cut['document']['journal'][-len(lines):]],
                                     [f'Passed “{title}” on a phone.' for title in expected])
                    self.assertEqual(cut['links']['commits']['1a2b3c4d'], 'https://github.com/example/app/commit/1a2b3c4d')

        for route, ending in (('/dashboard/checkout/confirm-subscription', 'd/checkout/confirm-subscription'),
                              ('d/checkout/confirm-reservation', 'd/checkout/confirm-reservation')):
            self.check_numbered_routes(tool, doc, runs, plan, common, route, ending)

    def check_numbered_routes(self, tool, doc, runs, plan, common, route, ending):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes

        wording = [f'{common} in {month} {route}' for month in ('August', 'September', 'October')]
        wording.append('Pay … ' + ending)
        lines = [dict(line, at=plan['plan']['updated']) for line in tool.named_finish(tool.drafted_finish(wording))]
        titles = [line['label'] for line in lines]
        self.assertEqual([title.split(' … ')[1] for title in titles],
                         [ending, ending[:28] + ' (2)', ending[:28] + ' (3)', ending])
        plan['plan']['finish'] = lines
        plan['plan']['approved']['snapshot']['finish'] = copy.deepcopy(lines[::-1])
        mark_outcomes(doc, lines)
        del doc['journal'][-3]['data']['finish']
        doc['journal'][-2]['subject'] = None
        for last in ('d', '5'):
            doc['state']['siblings'][0]['link'] = SIBLING[:-1] + last
            for block in (plan, None, {'absent': 'docs/plan.md'}, {'unreadable': 'plan.json at finish'}):
                with self.subTest(last=last, plan=next(iter(block or {}), None)):
                    cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=block)
                    if block is plan:
                        shared = cut['plan']['plan']
                        for rows in (shared['finish'], shared['approved']['snapshot']['finish'][::-1]):
                            self.assertEqual([row['label'] for row in rows], titles)
                            self.assertEqual([row['text'] for row in rows], wording)
                    self.assertEqual([event['data']['evidence'] for event in cut['document']['journal'][-4:]],
                                     [f'Passed “{title}” on a phone.' for title in titles])
                    self.assertEqual([row['text'] for row in cut['document']['state']['finish']], wording)

    def test_a_private_legacy_title_remains_readable_when_the_plan_omits_its_wording(self):
        from tests.delivery_views_page.sibling_outcomes import mark_outcomes

        doc, runs, plan, _, _ = full_record()
        lines, expected = [], []
        # A repeated final digit can also begin a word immediately after the link.
        for index, suffix in enumerate(('execute', 'after-payment-added-succeeded', '', '')):
            start = f'Check reports. Confirm order {index} on '
            text = start + SIBLING + suffix
            lines.append(dict(id=f'finish-{index}', text=text, label=start + '… ' + text[-31:],
                              at=plan['plan']['updated'], covers=dict(criteria=[], proofs=[])))
            expected.append(start + ('… web' if index < 3 else 'web') + suffix)
        # Repeating a known private excerpt in the record cannot make it public wording.
        for suffix in ('', '?order'):
            text = 'Check invoices … ' + (SIBLING + suffix)[-31:]
            lines.append(dict(id=f'finish-{len(lines)}', text=text, label=text,
                              at=plan['plan']['updated'], covers=dict(criteria=[], proofs=[])))
            expected.append('Check invoices … web' + suffix)
        mark_outcomes(doc, lines)
        del lines[0]['text']
        lines[1]['text'] = ''
        lines[2]['text'] = '    '
        plan['plan']['finish'] = lines
        plan['plan']['approved']['snapshot']['finish'] = copy.deepcopy(lines)
        cut = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan)
        shared = cut['plan']['plan']
        for source in (shared, shared['approved']['snapshot']):
            self.assertEqual([line['label'] for line in source['finish']], expected)
        self.assertEqual([entry['data']['evidence'] for entry in cut['document']['journal'][-len(lines):]],
                         [f'Passed “{title}” on a phone.' for title in expected])
        self.assertNotIn(SIBLING[-7:].encode(), public.encode(cut))

    def test_local_attempts_and_consultations_do_not_travel_with_a_named_run(self):
        from tests.delivery_views_page.model_attempts import exercise_public_views

        def publish(doc, runs, needs, local):
            plain = public.project(doc, runs, config(), needs=needs, source_fingerprint="1"*64)
            joined = copy.deepcopy(runs)
            joined["run-1"].update(models=local, **local)
            cut = public.project(doc, joined, config(), needs=needs, source_fingerprint="1"*64)
            self.assertEqual(public.encode(cut), public.encode(plain))
            return cut

        tracker = dict(takenAt="2026-10-22T12:00:00Z", items=[dict(subject="ENG-101", title="Check the till")])
        exercise_public_views(self, lambda _: tracker, publish)
        doc, runs = source()
        rows = [{"attemptId": "private-sentinel", "selected": {"model": "never-public"}}]
        runs["run-1"].update(models={"attempts": rows}, attempts=rows, consultations=rows,
                             disputes=rows, meters={"USD": 12}, knownAttempts=3)
        cut = public.project(doc, runs, config(), source_fingerprint="1"*64)
        self.assertEqual(cut["runs"]["run-1"]["runId"], "run-1")
        self.assertNotIn("private-sentinel", json.dumps(cut))
        self.assertNotIn("never-public", json.dumps(cut))
        clean = cut["runs"]["run-1"]
        self.assertFalse({"meters", "knownAttempts", "disputes"} & clean.keys())
        runs["run-1"] = dict(clean, attempts=rows, schemaVersion="model-observations/1", coverage="unknown",
                             conflicts=1, expected=None, pending=0)
        self.assertEqual(public.project(doc, runs, config(), source_fingerprint="1"*64), cut)

    def project(self, **kw):
        doc, runs = source()
        return public.project(doc, runs, config(), source_fingerprint='1' * 64, **kw)

    def test_the_snapshot_is_the_local_live_views_own_cut(self):
        doc, runs, plan, needs, files = full_record()
        local = render.line_map_data(doc, runs, FORGE, theme_key='hosted-delivery', history=None,
                                     plan=plan, needs=needs, files=files)
        value = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs, files=files)
        # Every block the local page embeds is published as the local page has it. The differences are the sibling's
        # hosted link, a read capability, and a base merge's nonce, which the local page takes for a commit.
        expected = copy.deepcopy(local)
        for entry in expected['document']['journal']:
            if entry['kind'] == 'base.merge.authorized':
                entry['data'].pop('token')
                expected['document']['story'] = value['document']['story']
        expected['links']['commits'].pop(MERGE_NONCE)
        for row in expected['document']['state']['siblings']:
            row.pop('link')
        for row in expected['document'].get('across', {}).get('groups', []):
            row.pop('link', None)
        self.assertEqual({key: value[key] for key in expected}, expected)
        self.assertEqual(set(value) - set(expected), {'schemaVersion', 'sourceFingerprint'})
        self.assertEqual(value['schemaVersion'], 'hosted-delivery-snapshot/3')
        self.assertEqual(value['view']['history'], None)
        Draft202012Validator(public.SCHEMA).validate(value)
        public.validate(value)
        # The local page's own blocks are the same construction.
        page = render.render_line_map(doc, runs, FORGE, theme_key='hosted-delivery', history=None, plan=plan,
                                      needs=needs, files=files)
        for key, element in [('document', 'delivery-state'), ('runs', 'delivery-runs'), ('reviews', 'delivery-reviews'),
                             ('links', 'delivery-links'), ('needs', 'delivery-needs'), ('files', 'delivery-files')]:
            self.assertEqual(local[key], block(page, element))

    def test_the_hosted_cuts_carry_the_machine_with_every_foreign_claim_as_slots_alone(self):
        """Finish line 5: what the machine is doing leaves it, and whose work it is doing does not."""
        views = render.state_views()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        folder = root / 'planted-machine'
        self.enterContext(mock.patch.dict(os.environ, {'AGENT_SKILLS_MACHINE_DIR': str(folder)}))
        self.enterContext(mock.patch.object(views, '_machine_name', return_value='planted-host'))
        self.enterContext(mock.patch.object(views, 'machine_reading', return_value={
            'cores': 10, 'load5': 26.44, 'diskFreeBytes': 4171235, 'swapUsedBytes': 21 * 2**30 + 5}))
        subprocess.run(['git', 'init', '-q', str(root / 'planted-checkout')], check=True)
        quieten(root / 'planted-checkout')
        state = root / 'planted-checkout' / 'state'
        state.mkdir()
        own = str((root / 'planted-checkout' / '.git').resolve())
        (state / 'state.json').write_text(json.dumps({'meta': {'headline': 'Ours', 'trackerParent': 'OWN-1'}}))
        at = [1_800_000_000.0]
        ledger = views._machine_module().Ledger(folder, clock=lambda: at[0])
        ledger.set_capacity(10, 'planted-capacity')
        story, other = [item['subject'] for name in ('queue', 'planned') for item in full_record()[0]['state'].get(name, [])][:2]
        foreign = {'repository': '/planted/path/planted-repository/.git', 'delivery': 'PLANTED-1', 'story': 'PLANTED-2'}
        measured = views._machine_module().Measured(0, 2400, None, 'passed')
        ledger.record_cost(own, 'run', 'planted-planted-own-label', measured)
        for label, slots, names in (
                ('planted-forced', 5, {**foreign, 'now_why': 'planted-reason'}),
                ('planted-own-label', 4, {'repository': own, 'delivery': 'OWN-1', 'story': story}),
                ('planted-whole', 1, {**foreign, 'stories': ['PLANTED-3', story]}),
                # The queue's own turn, waiting, with a story this record doesn't hold beside two it does.
                ('planted-ahead', 6, {**foreign, 'exclusive': True}),
                ('planted-turn', 3, {'repository': own, 'delivery': 'Ours', 'stories': [other, 'PLANTED-4', story]}),
                ('planted-suite', 2, {'repository': own, 'delivery': 'Ours', 'exclusive': True})):
            at[0] += 60
            self.addCleanup(ledger.request('run', f'planted-{label}', label=label, slots=slots, **names).release)
        local = render.read_machine_block(state)
        for planted in ('planted-host', 'planted-forced', 'planted-repository', 'PLANTED-1', 'PLANTED-2', 'PLANTED-3', 'planted-reason'):
            self.assertIn(planted, json.dumps(local), 'the local page draws it')
        cut = project_full(machine=local)
        # What is left is the fixture the hosted viewer's own tests draw, so the page is drawn from this very snapshot.
        expected = json.loads((ROOT / 'tests/delivery_views_page/machine-hosted.json').read_text(encoding='utf-8'))
        self.assertEqual(cut['machine'], expected)
        self.assertEqual([claim.get('stories') for claim in expected['running'] + expected['waiting']],
                         [None, [story], None, None, [other, story], []])
        self.assertEqual(([claim.get('usualSeconds') for claim in expected['running']], [claim.get('exclusive') for claim in expected['waiting']]),
                         ([None, 2400, None], [None, False, True]))
        # Another's run that has the machine to itself takes all of it, which is all that is said of it.
        whole = {**local, 'used': 1, 'running': [{**local['running'][0], 'slots': 1, 'exclusive': True}]}
        self.assertEqual([(value['running'], value['used']) for value in [project_full(machine=whole)['machine']]], [([{'slots': 10}], 10)])
        # The hub's cut: its members' own claims by the stories its lines draw, and the same nothing of anyone else's.
        hub = json.loads(ProgramProjectionTests.FIXTURE.read_text())
        doc = ProgramProjectionTests().doc()
        drawn = {'1': {'stories': [{'subject': key, 'title': key, 'lane': None, 'landed': False, 'landedAt': None} for key in (story, other)]}}
        program = public.project_program(doc, drawn, {}, source_fingerprint='c' * 64, machine=local)
        self.assertEqual(program['machine'], expected)
        self.assertNotIn('machine', hub)
        for value, schema in ((cut, public.SCHEMA), (program, public.PROGRAM_SCHEMA)):
            Draft202012Validator(schema).validate(value)
            said = json.dumps(value)
            self.assertNotIn('planted', said.lower())
            for private in ('4171235', own, str(root), 'readAt', 'OWN-1'):
                self.assertNotIn(private, said)
            # A fingerprint or a time may hold the same digits.
            self.assertNotRegex(said, rf'(?<![0-9a-f.]){os.getpid()}(?![0-9a-f])')
        # Whatever else a claim may come to hold, the receiver refuses it.
        for name, more in (('label', 'x'), ('delivery', 'x'), ('repository', 'x'), ('pid', 1), ('startedAt', '2026-10-30T11:00:00Z')):
            wrong = {**expected, 'running': [{'slots': 5, name: more}]}
            for value, check in ((cut, public.validate), (program, public.validate_program)):
                with self.subTest(name, check=check.__name__), self.assertRaises(public.ProjectionError):
                    check({**value, 'machine': wrong})
        for name in ('name', 'overrides', 'limits'):
            for value, check in ((cut, public.validate), (program, public.validate_program)):
                with self.subTest(name, check=check.__name__), self.assertRaisesRegex(public.ProjectionError, 'snapshot.unknown_field'):
                    check({**value, 'machine': {**expected, name: None}})

    def test_the_hosted_machine_says_only_that_a_ledger_can_t_be_read_and_nothing_of_one_with_no_claim(self):
        block = {'name': 'planted-host', 'unavailable': "it can't be read at /planted/path"}
        self.assertEqual(project_full(machine=block)['machine'], {'unavailable': True})
        Draft202012Validator(public.SCHEMA).validate(project_full(machine=block))
        idle = {'name': 'planted-host', 'capacity': 10, 'used': 0, 'running': [], 'waiting': [], 'load': 1.2, 'cores': 10,
                'swapUsedBytes': None, 'limits': None, 'readAt': '2026-10-30T11:00:00Z',
                'overrides': [{'label': 'planted', 'how': 'now', 'at': None, 'why': 'planted'}]}
        for machine in (idle, None):
            self.assertEqual(project_full(machine=machine), project_full())
        # Figures this system can't read stay unknown, and a small swap isn't rounded to none.
        busy = {**idle, 'used': 1, 'running': [{'slots': 1}], 'load': None, 'cores': None, 'swapUsedBytes': 440 * 2**20}
        self.assertEqual(project_full(machine=busy)['machine'], {'capacity': 10, 'used': 1, 'load': None, 'cores': None,
                         'swapUsedBytes': 512 * 2**20, 'running': [{'slots': 1}], 'waiting': []})

    def test_a_closed_delivery_s_cut_and_a_complete_program_s_hold_no_machine(self):
        busy = {'name': None, 'capacity': 10, 'used': 1, 'running': [{'slots': 1}], 'waiting': [], 'overrides': [], 'load': 2,
                'cores': 10, 'swapUsedBytes': None, 'limits': None, 'readAt': None}
        doc = full_record()[0]
        cut = lambda: public.project(doc, {}, FORGE, source_fingerprint='1' * 64, repository=ROOT, machine=busy)
        doc['journal'] = [entry for entry in doc['journal'] if entry['kind'] != 'delivery.closed']
        self.assertIn('machine', cut())
        doc['journal'].append({'id': 9003, 'at': '2026-10-30T12:00:00Z', 'kind': 'delivery.closed', 'lane': None, 'subject': None, 'data': {}})
        self.assertNotIn('machine', cut())
        # Work after the close reopens it, as the page and the watcher read it.
        for kind in ('lane.assigned', 'candidate.handed', 'check.started'):
            doc['journal'].append({'id': 9004, 'at': '2026-10-30T13:00:00Z', 'kind': kind, 'lane': 'lane-1', 'subject': None, 'data': {}})
            with self.subTest(kind):
                self.assertIn('machine', cut())
            doc['journal'].pop()
        program = ProgramProjectionTests().doc()
        fingerprints = set()
        for machine in (None, busy, {**busy, 'load': 2.3}, {**busy, 'load': 7}):
            fingerprints.add(public.project_program(program, {}, {}, source_fingerprint='c' * 64, machine=machine)['sourceFingerprint'])
        self.assertEqual(len(fingerprints), 3, 'another reading is another cut, and one that says the same is not')
        self.assertIn('c' * 64, fingerprints)
        program['program']['state'] = 'Complete'
        self.assertNotIn('machine', public.project_program(program, {}, {}, source_fingerprint='c' * 64, machine=busy))

    def test_a_held_run_publishes_its_count_check_results_and_failing_tests_and_no_path_pid_or_log(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = full_record()[0]
        file = json.loads((ROOT / 'tests/delivery_views_page/lane-run-file.json').read_text())
        story = doc['state']['planned'][0]['subject'] if doc['state'].get('planned') else doc['state']['queue'][0]['subject']
        start = {'id': 9001, 'at': '2026-10-30T11:00:00Z', 'kind': 'lane.run.started', 'lane': 'lane-1', 'subject': story,
                 'data': {'run': file['run'], 'kind': 'check', 'head': file['head'], 'total': 5}}
        planted = ['/planted/checkout/tests/test_pay.py::test_a', 'C:\\planted\\test_b', 'tests.test_pay.CardTests.test_c']
        failed = {'check': 'tests.test_pay', 'result': 'failed', 'seconds': 61.5, 'failing': planted, 'more': 3, 'log': '/planted/run.log'}
        (state / 'lane-runs').mkdir()
        (state / 'lane-runs' / f'{story}.json').write_text(json.dumps(
            {**file, 'results': [file['results'][0], failed], 'done': 2, 'log': '/planted/run.log', 'output': '/planted/out',
             'pid': 4171234, 'displaced': [{**file, 'run': 'planted'}]}))
        doc['journal'].append(start)
        cut = lambda: public.project(doc, {}, FORGE, source_fingerprint='1' * 64, repository=ROOT,
                                     lane_runs=render.read_lane_runs_block(state, doc))
        value = cut()
        Draft202012Validator(public.SCHEMA).validate(value)
        self.assertEqual(value['laneRuns'][story], {
            'run': file['run'], 'total': 5, 'done': 2, 'preparing': False, 'startedAt': file['startedAt'],
            'advancedAt': file['advancedAt'], 'check': file['check'],
            'results': [file['results'][0], {'check': 'tests.test_pay', 'result': 'failed', 'seconds': 61.5,
                                             'failing': ['tests.test_pay.CardTests.test_c'], 'more': 5}]})
        self.assertIn({'story': story, 'entry': 9001}, value['document']['laneLines'].values())
        said = json.dumps(value)
        for local in ('planted', '4171234', 'pidStarted', file['pidStarted'], 'run.log'):
            self.assertNotIn(local, said)
        # The run's own closing entry holds the same results, and says no more of the machine; the record keeps its own.
        doc['journal'].append({'id': 9002, 'at': '2026-10-30T12:00:00Z', 'kind': 'lane.run.finished', 'lane': 'lane-1', 'subject': story,
                               'answers': [9001], 'data': {'run': file['run'], 'kind': 'check', 'head': file['head'], 'result': 'failed',
                                                           'results': [{name: failed[name] for name in ('check', 'result', 'seconds', 'failing', 'more')}],
                                                           'failed': ['tests.test_pay']}})
        ended = cut()
        self.assertNotIn('laneRuns', ended)
        self.assertNotIn('planted', json.dumps(ended))
        self.assertEqual(ended['document']['journal'][-1]['data']['results'][0]['more'], 5)
        self.assertEqual(doc['journal'][-1]['data']['results'][0]['failing'], planted)
        # The receiver refuses a cut that carries anything else of the run.
        for name, more in (('pid', 1), ('log', 'x'), ('head', 'x')):
            with self.subTest(name), self.assertRaisesRegex(public.ProjectionError, 'snapshot.unknown_field'):
                public.validate({**value, 'laneRuns': {story: {**value['laneRuns'][story], name: more}}})

    def test_the_full_record_publishes_its_story_facts_paths_evidence_and_integration(self):
        value = project_full()
        self.assertEqual(value, json.loads((FIXTURES / 'valid-full-record.json').read_text(encoding='utf-8')))
        document, encoded = value['document'], json.dumps(value)
        self.assertIsInstance(document.get('story'), dict)
        self.assertEqual(document['state']['meta']['integration'],
                         {'base': 'integrate/app', 'target': 'main', 'remote': 'origin'})
        # The forge's checks on the change request are no fact any page draws, so no cut carries them.
        self.assertNotIn('integration', value)
        decided = document['journal'][-2]
        self.assertEqual((decided['kind'], decided['because'], decided['data']['why']),
                         ('decision.recorded', [decided['because'][0]],
                          'Measured with --output=/Users/operator/work/.orchestration/wait.json'))
        merged = next(entry for entry in document['journal'] if entry['kind'] == 'integration.merged')
        self.assertIn('targetHead', merged['data'])
        for text in ('tests/suite-budget.json', 'scripts/run-tests.py', '/tmp/wait.json', 'docs/plans/approved.md',
                     'Raised one finding', '.agent-skills/current/skills/run-delivery'):
            with self.subTest(text=text):
                self.assertIn(text, encoded)
        self.assertEqual(value['files'], full_record()[4])
        self.assertEqual(value['runs']['run-1']['roundDetail'][0]['briefs']['lens.security']['brief'],
                         {'text': 'Read docs/plans/approved.md first'})
        self.assertNotIn(SIBLING, encoded)
        self.assertEqual(document['state']['siblings'], [{'name': 'web', 'addedAt': document['journal'][-1]['at']}])

    def test_each_now_fixture_publishes_exactly_what_the_local_page_draws_its_now_from(self):
        """Both pages draw Now with the same line-map.js from the record and the Needs you list: the hosted cut of each
        stage and override carries those as the local page embeds them."""
        fixtures = sorted((ROOT / 'tests/fixtures/delivery-views/now').glob('*.json'))
        self.assertEqual(len(fixtures), 16)
        for path in fixtures:
            fixture = json.loads(path.read_text(encoding='utf-8'))
            with self.subTest(fixture=path.stem), tempfile.TemporaryDirectory() as folder:
                state = Path(folder)
                needs = None
                if fixture['needs'] is not None:
                    (state / render.NEEDS_FILE).write_text(json.dumps(fixture['needs']))
                    needs = render.read_needs_block(state)
                page = render.render_line_map(fixture['document'], {}, FORGE, theme_key='hosted-delivery', history=None,
                                              needs=needs)
                value = public.project(fixture['document'], {}, FORGE, source_fingerprint='1' * 64, needs=needs)
                for key, element in [('document', 'delivery-state'), ('needs', 'delivery-needs'), ('links', 'delivery-links'),
                                     ('view', 'delivery-view')]:
                    expected = block(page, element)
                    if key == 'view':
                        expected = {**expected, 'history': None}
                    self.assertEqual(value.get(key), expected, key)

    def test_a_shared_record_publishes_each_items_stamp_and_wordings_and_no_viewer(self):
        """The hosted page has no seat: its cut carries the shared list as the local page embeds it, stamps, all three
        wordings and both sentences, so it can name every owner, and never the seat a local page is drawn for."""
        doc = json.loads((ROOT / 'tests/fixtures/delivery-views/line-map/colead/document.json').read_text(encoding='utf-8'))
        seat = next(iter(doc['state']['meta']['collab']['seats']))
        said = lambda who: {'headline': f'{who} marks the draft ready', 'why': 'w', 'clears': 'c', 'who': who}
        written = {'spec': render.NEEDS_SPEC, 'running': False, 'at': '2026-10-30T12:00:00Z',
                   'summary': '1 thing needs you.', 'summaryAll': '1 thing needs Ben.',
                   'items': [{'holding': False, 'source': 'acceptance', 'text': 't', 'clears': 'c', 'kind': 'drafts',
                              'who': 'operator', 'scope': 'queue', 'seat': seat, 'said': said('You'),
                              'saidAll': said('Ben'), 'saidRole': said('Someone')}]}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / render.NEEDS_FILE).write_text(json.dumps(written))
            needs = render.read_needs_block(Path(folder))
        with mock.patch.object(render.review_state, 'local_seat', return_value=seat) as local:
            value = public.project(doc, {}, FORGE, source_fingerprint='1' * 64, needs=needs)
        local.assert_not_called()
        page = render.render_line_map(doc, {}, FORGE, theme_key='hosted-delivery', history=None, needs=needs, viewer=seat)
        self.assertEqual(value['needs'], block(page, 'delivery-needs'))
        [row] = value['needs']['items']
        self.assertEqual((row['scope'], row['seat'], row['saidAll']['who'], row['saidRole']['who']),
                         ('queue', seat, 'Ben', 'Someone'))
        self.assertEqual(value['needs']['summaryAll'], '1 thing needs Ben.')
        self.assertEqual(block(page, 'delivery-viewer'), {'seat': seat})
        self.assertNotIn('viewer', value)
        self.assertNotIn(seat, public.encode(value['view']).decode())
        Draft202012Validator(public.SCHEMA).validate(value)

    def test_a_base_merge_authorization_publishes_without_its_nonce(self):
        doc, runs, plan, needs, files = full_record()
        value = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs, files=files)
        [authorized] = [entry for entry in value['document']['journal'] if entry['kind'] == 'base.merge.authorized']
        self.assertEqual(authorized['data'], {'reviewed': 'a' * 40, 'baseCommits': ['b' * 40]})
        self.assertNotIn(MERGE_NONCE, public.encode(value).decode())
        self.assertEqual([entry for entry in doc['journal'] if entry['kind'] == 'base.merge.authorized'][0]['data']['token'],
                         MERGE_NONCE)
        # Any other credential-named fact is still refused.
        doc['journal'][-2]['data']['token'] = 'a credential'
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.credential_field$'):
            public.project(doc, runs, FORGE, source_fingerprint='1' * 64)

    def test_an_integration_step_moves_as_its_facts_are_journalled(self):
        doc, runs, plan, needs, files = full_record()
        kinds = [entry['kind'] for entry in doc['journal']]
        cut = kinds.index('integration.merged')
        earlier = {**doc, 'journal': doc['journal'][:cut]}
        before = public.project(earlier, runs, FORGE, source_fingerprint='1' * 64)
        after = public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
        self.assertEqual(before['document']['state']['meta']['integration']['base'], 'integrate/app')
        self.assertNotIn('integration.merged', [entry['kind'] for entry in before['document']['journal']])
        self.assertEqual([entry['kind'] for entry in after['document']['journal']][:len(kinds)], kinds)
        local = render.line_map_data(doc, runs, FORGE, theme_key='hosted-delivery', history=None)
        self.assertEqual(after['document']['story'], local['document']['story'])
        self.assertNotEqual(before['document']['story'], after['document']['story'])

    def test_links_come_from_what_the_local_page_shows_entry_facts_included(self):
        doc, runs = source()
        doc['journal'].append({'id': 2, 'at': '2026-11-15T00:01:00Z', 'kind': 'candidate.handed', 'lane': 'one',
                               'subject': 'APP-1', 'data': {'head': 'c' * 40, 'checks': [],
                                                            'changeRequest': 'https://github.com/example/app/pull/99'}})
        value = public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
        local = render.line_map_data(doc, runs, FORGE, theme_key='hosted-delivery', history=None)
        self.assertEqual(value['links'], local['links'])
        self.assertIn('c' * 40, value['links']['commits'])
        self.assertIn('https://github.com/example/app/pull/99', value['links']['changes'])

    def test_markup_stays_data_and_only_named_runs_are_selected(self):
        value = self.project()
        row = value['runs']['run-1']['roundDetail'][0]
        self.assertEqual(row['raised'][0]['summary'], '<img onerror=x>')
        self.assertEqual(value['document']['state']['queue'][0]['title'], '</script><b>Work</b>')
        self.assertNotIn('</script>', render.embed(value))
        # The local page draws only the runs its stops name; so does the hosted one.
        self.assertNotIn('unrelated', value['runs'])

    def test_a_configured_secret_anywhere_refuses_the_cut_with_its_code(self):
        canary = 'KNOWN-CREDENTIAL-CANARY'
        placements = {
            'journal fact': lambda doc, runs, plan, needs, files: doc['journal'][-1]['data'].update(why=f'used {canary}'),
            'state prose': lambda doc, runs, plan, needs, files: doc['state']['finish'][0].update(text=canary),
            'run brief': lambda doc, runs, plan, needs, files: runs['run-1']['roundDetail'][0]['briefs']['lens.security']
            ['brief'].update(text=canary),
            'plan': lambda doc, runs, plan, needs, files: plan['plan']['outcome'].update(summary=canary),
            'needs': lambda doc, runs, plan, needs, files: needs['items'][0].update(text=canary),
            'files': lambda doc, runs, plan, needs, files: files.update(note=canary),
            'a key': lambda doc, runs, plan, needs, files: doc['state']['meta'].update({canary: True}),
        }
        clean = project_full(secret_values=[canary])
        self.assertNotIn(canary, public.encode(clean).decode())
        for name, plant in placements.items():
            with self.subTest(placement=name):
                doc, runs, plan, needs, files = full_record()
                plant(doc, runs, plan, needs, files)
                with self.assertRaisesRegex(public.ProjectionError, '^snapshot.configured_secret$') as caught:
                    public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs,
                                   files=files, secret_values=[canary])
                self.assertNotIn(canary, str(caught.exception))
        raw = copy.deepcopy(clean)
        raw['document']['journal'][-1]['data']['why'] = canary
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.configured_secret$'):
            public.validate(raw, secret_values=[canary])
        self.assertIn('snapshot.configured_secret', hosted.PROJECTION_ERRORS)

    def test_a_credential_named_field_anywhere_refuses_the_cut_with_its_code(self):
        for key in ('password', 'token', 'secret', 'apiKey', 'api_key', 'API-KEY', 'credential', 'Authorization', 'cookie'):
            for place in ('journal fact', 'state', 'run', 'needs'):
                with self.subTest(key=key, place=place):
                    doc, runs, plan, needs, files = full_record()
                    holder = {'journal fact': doc['journal'][-2]['data'], 'state': doc['state']['meta'],
                              'run': runs['run-1']['roundDetail'][0], 'needs': needs['items'][0]}[place]
                    holder[key] = 'the value'
                    with self.assertRaisesRegex(public.ProjectionError, '^snapshot.credential_field$'):
                        public.project(doc, runs, FORGE, source_fingerprint='1' * 64, plan=plan, needs=needs,
                                       files=files)
        # A key that merely contains one of the words is an ordinary field.
        doc, runs, plan, needs, files = full_record()
        doc['state']['meta']['tokenBudget'] = 3
        public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
        self.assertIn('snapshot.credential_field', hosted.PROJECTION_ERRORS)

    def test_a_siblings_hosted_link_is_left_out_wherever_the_record_holds_it(self):
        doc, runs, plan, needs, files = full_record()
        last = doc['journal'][-1]
        doc['journal'].append({'id': last['id'] + 1, 'at': last['at'], 'kind': 'sibling.added', 'lane': None,
                               'subject': None, 'data': {'sibling': 'web', 'link': SIBLING}})
        doc['journal'].append({'id': last['id'] + 2, 'at': last['at'], 'kind': 'decision.recorded', 'lane': None,
                               'subject': None, 'data': {'text': f'Follow web at {SIBLING}', 'why': 'It rejoins first.'}})
        doc['state']['meta']['seen'] = {SIBLING: 'read'}
        doc['across'] = {'groups': [{'name': 'web', 'link': SIBLING, 'fresh': True}], 'held': {}}
        original = copy.deepcopy(doc)
        value = public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
        self.assertNotIn('e' * 64, json.dumps(value))
        self.assertEqual(value['document']['across']['groups'][0]['name'], 'web')
        self.assertEqual(value['document']['journal'][-2]['data'], {'sibling': 'web'})
        self.assertEqual(value['document']['journal'][-1]['data']['text'], 'Follow web at web')
        self.assertEqual(value['document']['state']['meta']['seen'], {'web': 'read'})
        self.assertEqual(doc, original)

    def test_a_record_holding_a_siblings_link_and_its_hubs_keeps_only_the_hub_link(self):
        doc, runs, plan, needs, files = full_record()
        last = doc['journal'][-1]
        doc['journal'].append({'id': last['id'] + 1, 'at': last['at'], 'kind': 'sibling.added', 'lane': None,
                               'subject': None, 'data': {'sibling': 'web', 'link': SIBLING}})
        doc['across'] = {'groups': [{'name': 'web', 'link': SIBLING, 'fresh': True}], 'held': {}}
        hub = {'name': 'Admin data layer', 'href': 'https://deliveries.example.com/p/' + 'c' * 64}
        value = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, program=hub)
        public.validate(value)
        self.assertNotIn('e' * 64, json.dumps(value))
        self.assertEqual(value['view']['program'], hub)
        self.assertEqual(value['document']['journal'][-1]['data'], {'sibling': 'web'})
        # A hub on another port is no link the viewer serves: the cut is refused, though its pattern alone would pass.
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.unsafe_link$'):
            public.project(doc, runs, FORGE, source_fingerprint='1' * 64,
                           program={**hub, 'href': 'https://deliveries.example.com:8443/p/' + 'c' * 64})

    def test_byte_text_and_list_bounds_stay(self):
        value = self.project()
        self.assertEqual(public.MAX_BYTES, 16 * 1024 * 1024)

        class SizedBytes:
            def __init__(self, length): self.length = length
            def __len__(self): return self.length
        with mock.patch.object(public, 'encode', return_value=SizedBytes(16 * 1024 * 1024)):
            public.validate(value)
        with mock.patch.object(public, 'encode', return_value=SizedBytes(16 * 1024 * 1024 + 1)):
            with self.assertRaisesRegex(public.ProjectionError, '^snapshot.byte_bound$'):
                public.validate(value)
        for edit, code in [
            (lambda v: v['document']['journal'][0]['data'].update(note='x' * 65537), 'snapshot.text_bound'),
            (lambda v: v['document']['state'].update(followups=[{}] * 10001), 'snapshot.list_bound'),
            (lambda v: v['document']['state']['meta'].update({'k' * 2049: 1}), 'snapshot.text_bound'),
        ]:
            with self.subTest(code=code):
                bad = copy.deepcopy(value)
                edit(bad)
                with self.assertRaisesRegex(public.ProjectionError, f'^{re.escape(code)}$'):
                    public.validate(bad)
        at_bound = copy.deepcopy(value)
        at_bound['document']['journal'][0]['data']['note'] = 'x' * 65536
        public.validate(at_bound)

    def test_a_text_past_the_bound_is_cut_in_the_cut_saying_so_and_the_record_keeps_it_whole(self):
        for size in (65536, 65537, 164896):
            with self.subTest(size=size):
                doc, runs = source()
                detail = ('abcd ' * 40000)[:size]
                doc['journal'].append({'id': 2, 'at': '2026-11-15T00:00:01Z', 'kind': 'candidate.stopped', 'lane': 'one',
                                       'subject': 'APP-1', 'data': {'reason': 'sync_step_failed', 'detail': detail}})
                kept = copy.deepcopy(doc)
                value = public.project(doc, runs, config(), source_fingerprint='1' * 64)
                said = value['document']['journal'][-1]['data']['detail']
                if size == 65536:
                    self.assertEqual(said, detail)
                else:
                    # Character 65,000 starts a word, so the cut keeps the first 65,000, less the space before it.
                    self.assertEqual(said, detail[:64999] + f' … ({size:,} characters; the record holds them whole)')
                # Every text the cut derives from it, the story's own included, is within the bound; the record isn't
                # touched, and the fingerprint stays the source's.
                self.assertLessEqual(max(len(text) for text in public._strings(value)), 65536)
                self.assertEqual(doc, kept)
                self.assertEqual(value['sourceFingerprint'], '1' * 64)
        # A text outside the record's own blocks, a run's brief, is cut the same way.
        doc, runs = source()
        runs['run-1']['roundDetail'][0]['briefs']['lens.security']['brief']['text'] = 'b ' * 35000
        value = public.project(doc, runs, config(), source_fingerprint='1' * 64)
        self.assertEqual(value['runs']['run-1']['roundDetail'][0]['briefs']['lens.security']['brief']['text'],
                         'b ' * 32499 + 'b … (70,000 characters; the record holds them whole)')

    def test_bounded_cuts_values_at_a_whitespace_run_and_never_keys(self):
        said = lambda length: f'… ({length:,} characters; the record holds them whole)'
        long = 'v ' * 35000
        self.assertEqual(public.bounded({'a': [long, 'short', 3, None], 'b': {'c': long}}),
                         {'a': ['v ' * 32499 + 'v ' + said(70000), 'short', 3, None], 'b': {'c': 'v ' * 32499 + 'v ' + said(70000)}})
        for name, text, cut in (
                # A run of non-whitespace the cut would split goes whole, however early it starts.
                ('a run from character 60,001', 'x' * 60000 + ' ' + 'T' * 10000 + ' tail', 'x' * 60000 + ' ' + said(70006)),
                # Whitespace at character 65,000 splits nothing: the first 65,000 stay.
                ('whitespace at character 65,000', 'y' * 65000 + ' ' + 'z' * 10000, 'y' * 65000 + ' ' + said(75001)),
                ('a run ending at character 65,000', 'w' * 64000 + ' ' + 'q' * 999 + ' ' + 'r' * 5000,
                 'w' * 64000 + ' ' + 'q' * 999 + ' ' + said(70001)),
                # One run with no whitespace at all keeps nothing but the marker.
                ('one run', 'v' * 70000, said(70000)),
                ('whitespace and then one run', ' ' * 10 + 'v' * 70000, said(70010))):
            with self.subTest(name):
                self.assertEqual(public.bounded(text), cut)
        doc, runs = source()
        doc['state']['meta']['k' * 2049] = 1
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.text_bound$'):
            public.project(doc, runs, config(), source_fingerprint='1' * 64)

    def test_a_configured_secret_the_cut_would_split_is_dropped_whole_wherever_the_text_is(self):
        secret = 'S3CRETTOKEN-' + 'q' * 20
        for place, at in (('journal', 64990), ('journal', 70000), ('run brief', 64990)):
            with self.subTest(place=place, at=at):
                doc, runs = source()
                text = 'x ' * (at // 2) + secret + ' x' * ((165000 - at) // 2)
                if place == 'journal':
                    doc['journal'].append({'id': 2, 'at': '2026-11-15T00:00:01Z', 'kind': 'candidate.stopped',
                                           'lane': 'one', 'subject': 'APP-1',
                                           'data': {'reason': 'sync_step_failed', 'detail': text}})
                else:
                    runs['run-1']['roundDetail'][0]['briefs']['lens.security']['brief']['text'] = text
                value = public.project(doc, runs, config(), source_fingerprint='1' * 64, secret_values=(secret,))
                published = public.encode(value).decode()
                self.assertNotIn(secret[:4], published)
                self.assertIn('characters; the record holds them whole)', published)

    def test_unsafe_links_are_not_published(self):
        doc, runs = source()
        doc['state']['queue'][0]['changeRequest'] = 'javascript:alert(1)'
        value = public.project(doc, runs, config(), source_fingerprint='1' * 64)
        self.assertEqual(value['links']['changes'], {})
        bad = copy.deepcopy(value)
        bad['links']['issues']['APP-1'] = 'https://user:pass@example.com/a'
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.unsafe_link$'):
            public.validate(bad)
        # Only a file link keeps a fragment, to open its file at a line; an issue, commit or change link never does.
        fragment = copy.deepcopy(value)
        fragment['links']['issues']['APP-1'] = 'https://example.com/issue/APP-1#x'
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.unsafe_link$'):
            public.validate(fragment)
        # As many file links as a page may hold fit in a cut.
        self.assertEqual(public.SCHEMA['properties']['links']['properties']['files']['maxProperties'],
                         render.FILE_LINKS_MAX)

    def reviewed(self, folder: Path) -> tuple[Path, str, dict, dict]:
        """A repository whose one commit holds two files, and a record whose review round on that commit cites them."""
        subprocess.run(['git', 'init', '-q', str(folder)], check=True)
        quieten(folder)
        for name in ('src/app/main.py', 'docs/plan.md'):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text('line\n' * 20, encoding='utf-8')
        subprocess.run(['git', '-C', str(folder), 'add', '-A'], check=True)
        subprocess.run(['git', '-C', str(folder), '-c', 'user.name=Lens', '-c', 'user.email=lens@example.invalid',
                        'commit', '-q', '-m', 'reviewed'], check=True)
        head = subprocess.run(['git', '-C', str(folder), 'rev-parse', 'HEAD'], check=True, capture_output=True,
                              text=True).stdout.strip()
        doc, runs = source()
        detail = runs['run-1']['roundDetail'][0]
        detail['candidateRef'] = head
        detail['raised'][0]['summary'] = 'Guard it (src/app/main.py:4-6) and say so (plan.md:2); (gone.py:1) stays words.'
        return folder, head, doc, runs

    def test_a_review_notes_file_references_open_on_the_forge_as_on_the_local_page(self):
        with tempfile.TemporaryDirectory() as temporary:
            repository, head, doc, runs = self.reviewed(Path(temporary))
            local = render.line_map_data(doc, {'run-1': runs['run-1']}, FILE_FORGE, theme_key='local', history=None,
                                         repository=repository)
            value = public.project(doc, runs, FILE_FORGE, source_fingerprint='1' * 64, repository=repository)
        blob = f'https://github.com/example/app/blob/{head}'
        self.assertEqual(value['links']['files'], {f'{head} src/app/main.py:4-6': f'{blob}/src/app/main.py#L4',
                                                   f'{head} plan.md:2': f'{blob}/docs/plan.md#L2'})
        # The same links the local page draws from, and a cut both validators accept.
        self.assertEqual(value['links']['files'], local['links']['files'])
        Draft202012Validator(public.SCHEMA).validate(value)
        public.validate(value)

    def test_a_file_link_off_https_or_outside_the_tree_never_reaches_the_cut(self):
        sha = 'a' * 40
        good = {f'{sha} src/app/main.py:4': f'https://github.com/example/app/blob/{sha}/src/app/main.py#L4',
                f'{sha} ./docs/plan.md:2-3': f'https://github.com/example/app/blob/{sha}/docs/plan.md#L2'}
        bad = {f'{sha} ../secrets.env:1': f'https://github.com/example/app/blob/{sha}/../secrets.env#L1',
               f'{sha} src/../../etc/passwd:1': f'https://github.com/example/app/blob/{sha}/etc/passwd#L1',
               f'{sha} /etc/passwd:1': f'https://github.com/example/app/blob/{sha}/etc/passwd#L1',
               f'{sha} src/./main.py:1': f'https://github.com/example/app/blob/{sha}/src/main.py#L1',
               f'{sha} src/..:1': f'https://github.com/example/app/blob/{sha}/src#L1',
               f'{sha} ..:1': f'https://github.com/example/app/blob/{sha}/#L1',
               f'{sha} src/app/http.py:1': f'http://github.com/example/app/blob/{sha}/src/app/http.py#L1',
               f'{sha} src/app/script.py:1': 'javascript:alert(1)',
               f'{sha} src/app/user.py:1': f'https://user:pass@github.com/example/app/blob/{sha}/src/app/user.py#L1',
               f'{sha} src/app/query.py:1': f'https://github.com/example/app/blob/{sha}/src/app/query.py?raw=1#L1'}
        doc, runs = source()
        with mock.patch.object(public.render, 'file_links', return_value={**good, **bad}):
            value = public.project(doc, runs, FILE_FORGE, source_fingerprint='1' * 64, repository=ROOT)
        self.assertEqual(value['links']['files'], good)
        for key, href in bad.items():
            with self.subTest(key=key):
                planted = copy.deepcopy(value)
                planted['links']['files'][key] = href
                with self.assertRaises(public.ProjectionError):
                    public.validate(planted)
        # The receiver's schema holds the path rule on its own.
        for key in [key for key in bad if 'http' not in key and 'script' not in key and 'user' not in key
                    and 'query' not in key]:
            with self.subTest(schema=key):
                planted = copy.deepcopy(value)
                planted['links']['files'][key] = good[f'{sha} src/app/main.py:4']
                self.assertTrue(list(Draft202012Validator(public.SCHEMA).iter_errors(planted)))

    def test_with_no_file_url_the_cut_carries_no_files_and_is_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            repository, head, doc, runs = self.reviewed(Path(temporary))
            with_repository = public.project(doc, runs, FORGE, source_fingerprint='1' * 64, repository=repository)
            without = public.project(doc, runs, FORGE, source_fingerprint='1' * 64)
            linked = public.project(doc, runs, FILE_FORGE, source_fingerprint='1' * 64, repository=repository)
        self.assertNotIn('files', with_repository['links'])
        self.assertEqual(public.encode(with_repository), public.encode(without))
        # Only the files differ when the forge names a fileUrl.
        linked['links'].pop('files')
        self.assertEqual(public.encode(linked), public.encode(without))

    def test_other_snapshot_versions_and_unknown_top_level_fields_are_refused(self):
        value = self.project()
        for version in ('hosted-delivery-snapshot/1', 'hosted-delivery-snapshot/2', 'hosted-delivery-snapshot/4'):
            with self.subTest(version=version), self.assertRaisesRegex(public.ProjectionError, '^snapshot.const$'):
                public.validate({**copy.deepcopy(value), 'schemaVersion': version})
        with self.assertRaisesRegex(public.ProjectionError, '^snapshot.unknown_field$'):
            public.validate({**copy.deepcopy(value), 'operator': 'someone@example.com'})
        self.assertEqual(hosted.RENDERER, 'delivery-line-map/3')

    def test_source_cut_rejects_mutation_missing_to_present_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); path = root / 'state.json'; path.write_text('old')
            def mutate(): path.write_text('new'); return self.project()
            with self.assertRaises(public.SourceChanged): public.capture(root, ['state.json'], mutate)
            def appear(): (root / 'plan.json').write_text('{}'); return self.project()
            with self.assertRaises(public.SourceChanged): public.capture(root, ['state.json', 'plan.json'], appear)
            (root / 'escape').symlink_to(root.parent)
            with self.assertRaises(public.ProjectionError): public.capture(root, ['escape/private'], self.project)
            value = public.capture(root, ['state.json', 'plan.json'], self.project)
            self.assertRegex(value['sourceFingerprint'], '^[a-f0-9]{64}$')
            same = public.capture(root, ['state.json', 'plan.json'], self.project)
            self.assertEqual(value['sourceFingerprint'], same['sourceFingerprint'])
            path.write_text('different source')
            changed = public.capture(root, ['state.json', 'plan.json'], self.project)
            self.assertNotEqual(changed['sourceFingerprint'], value['sourceFingerprint'])
            path.unlink(); path.write_text('different source')
            replaced = public.capture(root, ['state.json', 'plan.json'], self.project)
            self.assertNotEqual(replaced['sourceFingerprint'], changed['sourceFingerprint'])
            def added_review(): (root / 'round.json').write_text('{}'); return self.project()
            with self.assertRaises(public.SourceChanged):
                public.capture(root, lambda: [p.name for p in root.glob('*.json')], added_review)
            with mock.patch.object(public.time, 'monotonic', side_effect=[0, 0, 61]):
                with self.assertRaises(public.SourceChanged): public.capture(root, ['state.json'], self.project)

    def test_the_cut_carries_the_plans_decisions_and_the_calls_on_them_as_the_record_holds_them(self):
        """The plan chapter draws a call under its decision from these facts, so none may be cut on the way."""
        expected = json.loads((FIXTURES / 'valid-plan-decisions.json').read_text())
        document = {name: expected['document'][name] for name in ('state', 'journal')}
        plan = expected['plan']['plan']
        self.assertTrue(plan['decisions'][1]['kept'] and plan['superseded'])
        value = public.project(copy.deepcopy(document), {}, FORGE, source_fingerprint='1' * 64, plan={'plan': copy.deepcopy(plan)})
        self.assertEqual(value['plan'], {'plan': plan})
        self.assertEqual(value['document']['journal'], document['journal'])
        self.assertEqual(document['journal'][1]['data'], {'text': 'Accepted at 38 checks, not 30.', 'why': 'Only step (c) gets under 30.',
                                                          'decides': [2], 'outcome': 'not-met', 'by': 'lead'})

    def test_shared_fixtures_have_meaningful_acceptance_and_rejection(self):
        manifest = json.loads((FIXTURES / 'manifest.json').read_text())
        self.assertTrue(any(row['valid'] for row in manifest['cases']))
        self.assertTrue(any(not row['valid'] for row in manifest['cases']))
        listed = {row['file'] for row in manifest['cases']}
        self.assertEqual(listed, {path.name for path in FIXTURES.glob('*.json')} - {'manifest.json'})
        for row in manifest['cases']:
            with self.subTest(row=row['file']):
                value = json.loads((FIXTURES / row['file']).read_text())
                if row['valid']:
                    public.validate(value)
                    Draft202012Validator(public.SCHEMA).validate(value)
                    self.assertTrue(value['document']['state']['queue'] or value.get('plan'))
                else:
                    with self.assertRaises(public.ProjectionError): public.validate(value)
                    if row['layer'] == 'schema':
                        self.assertTrue(list(Draft202012Validator(public.SCHEMA).iter_errors(value)))


# The withdrawn rule, by meaning: each way the corpus said that the hosted page leaves something of the record out for
# privacy. Absent from the projection's code, the publisher, the viewer, and every promise about what a hosted link shows.
WITHDRAWN = [
    r'local[- ]references?', r'local[- ]paths?', r'local[- ]prose', r'omission marker', r'omitted visibly',
    r'Local reference omitted', r'not published', r'unpublished', r'publishes no (facts|story)',
    r'carries no (story|facts)', r'none of its facts', r'privacy', r'redact', r'allowlist', r'workstation',
    r'hostedCut', r'option[- ]path', r'leaves? out the steps', r'unrelated[_ ]evidence', r'unregistered[_ ]kind',
    r'execution details', r'no other facts', r'and no story\b', r'identity and kind', r'no link a fact names',
]
WITHDRAWN_FILES = [
    'skills/delivery-views/scripts/public_projection.py', 'skills/delivery-views/references/hosted-snapshot.schema.json',
    'hosted/delivery-viewer/scripts/build-assets.mjs', 'hosted/delivery-viewer/src/protocol.ts',
    'hosted/delivery-viewer/src/viewer.ts', 'docs/hosted-deliveries.md',
]


def hosted_sections():
    """The delivery-views skill page's hosted publishing section and the catalog's line for the skill."""
    page = (ROOT / 'skills/delivery-views/SKILL.md').read_text(encoding='utf-8')
    start = page.index('Every send comes from a fresh coherent cut')
    end = page.index('Pending bytes use immutable')
    entry = next(row for row in json.loads((ROOT / 'catalog.json').read_text(encoding='utf-8'))['skills']
                 if row['id'] == 'delivery-views')
    texts = {'SKILL.md hosted section': page[start:end], 'catalog degradedBehavior': sentence_text(entry['degradedBehavior'])}
    for name in ('delivery-views', 'run-delivery', 'linear', 'jira'):
        profile = json.loads((ROOT / f'profiles/{name}.json').read_text(encoding='utf-8'))
        texts[f'profiles/{name}.json description'] = sentence_text(profile['description'])
    schemas = json.loads((ROOT / 'skills/orchestrate-work/references/schemas.json').read_text(encoding='utf-8'))
    texts['delivery-state siblings description'] = schemas['delivery-state/1']['properties']['siblings']['description']
    return texts


def hosted_moves_section():
    """The skill page's subsection on how a hosted page loads and moves, searched only for withdrawn words."""
    page = (ROOT / 'skills/delivery-views/SKILL.md').read_text(encoding='utf-8')
    start = page.index('### How a hosted page loads and moves')
    return {'SKILL.md how a hosted page loads and moves': page[start:page.index('### The hosted program hub', start)]}


class WithdrawnRuleTests(unittest.TestCase):
    def test_the_withdrawn_privacy_rule_is_absent_by_every_synonym(self):
        texts = {name: (ROOT / name).read_text(encoding='utf-8') for name in WITHDRAWN_FILES}
        texts.update(hosted_sections())
        texts.update(hosted_moves_section())
        for name, text in texts.items():
            flat = ' '.join(text.split())
            for pattern in WITHDRAWN:
                with self.subTest(file=name, pattern=pattern):
                    self.assertIsNone(re.search(pattern, flat, re.I))
        for gone in ('OMITTED_LOCAL_REFERENCE', 'LOCAL_PATH', 'JOURNAL_MEMBERS', 'PROSE_FIELDS', '_has_local_path',
                     '_omit_local_prose', '_registered_kinds', '_project'):
            with self.subTest(attribute=gone):
                self.assertFalse(hasattr(public, gone))
        for code in ('snapshot.local_path', 'snapshot.unregistered_kind', 'snapshot.unrelated_evidence'):
            with self.subTest(code=code):
                self.assertNotIn(code, hosted.PROJECTION_ERRORS)

    def test_the_kept_rule_is_said_where_a_hosted_link_is_described(self):
        texts = {name: (ROOT / name).read_text(encoding='utf-8') for name in ('docs/hosted-deliveries.md',)}
        texts.update({name: text for name, text in hosted_sections().items() if name != 'delivery-state siblings description'})
        for name, text in texts.items():
            flat = ' '.join(text.split())
            with self.subTest(file=name):
                self.assertRegex(flat, r'what the local live view shows')
                self.assertRegex(flat, r'(configured secret|credential)')

    def test_any_conforming_service_is_said_to_be_a_valid_origin(self):
        page = ' '.join((ROOT / 'skills/delivery-views/SKILL.md').read_text(encoding='utf-8').split())
        self.assertIn('Publishing is disabled without this member. Any service that conforms to `hosted-delivery-api/1`'
                      ' is a valid origin: the Cloudflare Worker, the portable container built from the release\'s'
                      ' service bundle, or your own implementation that passes the conformance suite.', page)
        sentence = ('Any service that conforms to hosted-delivery-api/1 is a valid hosted origin: the Cloudflare Worker,'
                    ' the portable container built from the release\'s verified service bundle, or one\'s own'
                    ' implementation that passes the conformance suite.')
        texts = {name: text for name, text in hosted_sections().items()
                 if name == 'catalog degradedBehavior' or name.startswith('profiles/')}
        self.assertEqual(len(texts), 5)
        for name, text in texts.items():
            with self.subTest(file=name):
                self.assertIn(sentence, text)


CROSS_FIXTURE = FIXTURES / 'program/valid-cross-repository.json'


class ProgramProjectionTests(unittest.TestCase):
    """A program hub's public cut: its closed contract, no local path or address, and member links only as hosted
    delivery pages the publisher holds."""

    FIXTURE = FIXTURES / 'program/valid-releasing.json'
    SCHEMA = json.loads((ROOT / 'skills/delivery-views/references/hosted-program-snapshot.schema.json').read_text())

    def doc(self) -> dict:
        line = lambda row, state, found, **extra: {
            'row': row, 'key': f'PH-{row}', 'title': f'Epic {row}', 'plan': f'docs/plans/p/epic-{row}.md', 'scope': '',
            'dependsOn': [], 'cutFrom': None, 'member': True, 'found': found, 'planFile': True, 'reviewAligned': True,
            'state': state, 'marks': [], 'stops': [1, 2] if found['source'] in ('record', 'archive') else None,
            'release': None, 'from': None, 'dashed': found['source'] not in ('record', 'archive'), **extra}
        return {'schemaVersion': 'delivery-program/1', 'updated': '2026-12-03T12:00:00Z',
                'program': {'name': 'Hub', 'plan': 'docs/plans/p/plan.md', 'folder': 'p', 'default': 'main',
                            'state': 'Underway', 'headline': 'Line 1 is running: 1 of 2 stops.', 'note': None,
                            'closed': [0, 3], 'attention': {'needs': [], 'waiting': []}},
                'lines': [line(1, 'Building', {'source': 'record', 'path': '/Users/operator/repo/.orchestration/state'}),
                          line(2, 'Ready', {'source': 'preview', 'path': '/Users/operator/repo/.orchestration/plan-preview/x'}),
                          {**line(3, 'Proposed', {'source': 'none'}), 'key': None, 'plan': None, 'member': False}],
                'warnings': ['row 4 names PH-4 with a plan outside docs/plans/p/, so it is no member of this program']}

    def test_program_attention_and_its_derived_headline_do_not_repeat_local_diagnostics(self) -> None:
        sheet = render._program_model().program_state
        since = '2026-12-03T10:00:00Z'
        for path in ('/home/PRIVATE-HUB/item', '/Users/PRIVATE-HUB/project', r'C:\Users\PRIVATE-HUB\work'):
            item = dict(holding=True, who='operator', kind='question', since=since, text='Approval required',
                        said=dict(headline=f'Inspect {path}/.orchestration/error.log'))
            facts = sheet.record_facts({}, [], dict(running=True, items=[item]), live=True)
            waits = [dict(party=path + suffix, since=since) for suffix in ('/one', '/two')]
            line = dict(row=1, state='Needs you', needs=facts['needs'], waits=waits)
            doc = self.doc()
            doc['lines'][0].update(state='Needs you', waitingOn=[w['party'] for w in waits] + ['Finance', 'Local dependency 1'])
            doc['program'].update(**sheet.program_state([line]), attention=sheet.attention([line]))
            original = copy.deepcopy(doc)
            self.assertIn('PRIVATE-HUB', doc['program']['headline'])
            cut = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
            self.assertEqual(doc, original)
            self.assertNotIn(b'PRIVATE-HUB', public.encode(cut))
            question, = cut['program']['attention']['needs']
            self.assertEqual((question['kind'], question['rows'], question['since']), ('question', [1], since))
            self.assertIn('Line 1', cut['program']['headline'])
            self.assertIn('Finance', cut['lines'][0]['waitingOn'])
            self.assertEqual(len(set(cut['lines'][0]['waitingOn'])), 4)
            self.assertEqual([w['party'] for w in cut['program']['attention']['waiting']], cut['lines'][0]['waitingOn'][:2])
            self.assertEqual(cut['program']['attention']['waiting'][0]['since'], since)
            Draft202012Validator(self.SCHEMA).validate(cut)

        contaminated = copy.deepcopy(doc)
        program = contaminated['program']
        program['note'] = 'Check /home/PRIVATE-NOTE/readme'
        program['attention']['needs'][0].update(kind='/home/PRIVATE-KIND/notice', since='/home/PRIVATE-DATE/seen')
        program['attention']['waiting'][0]['since'] = '/home/PRIVATE-WAIT/seen'
        original = copy.deepcopy(contaminated)
        value = public.project_program(contaminated, {}, {}, source_fingerprint='a' * 64)
        self.assertEqual(contaminated, original)
        self.assertNotIn(b'PRIVATE-', public.encode(value))
        safe = value['program']['attention']
        self.assertIsNone(value['program']['note'])
        self.assertIsNone(safe['needs'][0]['kind'])
        self.assertIsNone(safe['needs'][0]['since'])
        self.assertIsNone(safe['waiting'][0]['since'])
        self.assertEqual(safe['waiting'][1]['since'], since)
        self.assertEqual(safe['needs'][0]['rows'], [1])
        Draft202012Validator(self.SCHEMA).validate(value)

    def test_a_private_program_headline_keeps_the_asking_line_after_a_ship_request(self) -> None:
        builder = render._program_model()
        sheet = builder.program_state
        closed = dict(row=1, state='Closed', release=dict(state=None, branch=None, waiting=True))
        doc = self.doc()
        member = doc['lines'][0]

        def build(lines):
            doc['lines'] = [dict(member, row=line['row'], key=f"PH-{line['row']}", state=line['state'],
                                 marks=line.get('marks', []), release=line.get('release')) for line in lines]
            doc['program'].update(**sheet.program_state(lines), **builder.attention(lines))

        def draw(notices):
            facts = sheet.record_facts({}, [], dict(running=True, items=notices), live=True)
            build([closed, dict(row=12, state='Needs you', needs=facts['needs'])])
            builder.validate(doc)
            self.assertTrue(doc['program']['headline'].startswith('Line 12 needs you'))
            cut = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
            self.assertNotIn(b'PRIVATE-HUB', public.encode(cut))
            ship, *needs = cut['program']['attention']['needs']
            self.assertEqual(ship, doc['program']['attention']['needs'][0])
            self.assertEqual((ship['kind'], ship['rows']), ('shipPullRequest', [1]))
            self.assertEqual([row['rows'] for row in needs], [[12]] * len(notices))
            return cut['program']['headline'], needs

        public_question = dict(kind='question', holding=True, who='operator', text='Confirm the totals.')
        for words in ('Inspect log=/builds/PRIVATE-HUB/project/supervisor.log', 'Inspect /Users/PRIVATE-HUB/work',
                      'lead-wait --output=/tmp/tmp.PRIVATE-HUB/wait.json',
                      'lead-wait --output "/Shared Work/PRIVATE-HUB/wait.json"', 'lead-wait --output /PRIVATE-HUB.json',
                      'fullHealth failed at aabbccddee: PRIVATE-HUB/project/pytest.log',
                      'fullHealth failed at aabbccddee: PRIVATE-HUB/project/pytest.log\n  after    midnight',
                      'fullHealth failed: PRIVATE-HUB/project/pytest.log...\n'):
            with self.subTest(words=words):
                kind = None if words.startswith('fullHealth') else 'question'
                notice = dict(kind=kind, holding=True, who='operator', text=words)
                headline, (clean, other) = draw([notice, public_question])
                self.assertEqual(headline, 'Line 12 needs your attention.')
                self.assertEqual(clean['kind'], kind)
                if kind is None:
                    self.assertIn('investigate', clean['text'])
                original, reversed_rows = draw([public_question, notice])
                self.assertEqual(original, 'Line 12 needs you: Confirm the totals.')
                self.assertEqual(reversed_rows, [other, clean])
                self.assertEqual(other['text'], 'Confirm the totals.')
        # Skip a stale line without a retained need. The clipped failure comes before the next live question.
        clipped = dict(kind='healthFailed', who='operator', text='Failed at PRIVATE-HUB/pytest.log ' + 'x' * 1970)
        build([closed, dict(row=11, state='Needs you', marks=[dict(kind='stale')], needs=[]),
               dict(row=12, state='Needs you', needs=[clipped]), dict(row=17, state='Needs you', needs=[public_question])])
        doc['program']['headline'] = doc['program']['headline'][:780] + '…'
        builder.validate(doc)
        shortened = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
        self.assertNotIn(b'PRIVATE-HUB', public.encode(shortened))
        self.assertEqual(shortened['program']['headline'], 'Line 12 needs your attention.')
        ship, failure, later = shortened['program']['attention']['needs']
        self.assertEqual((ship['rows'], failure['rows'], later['rows']), ([1], [12], [17]))
        self.assertIn('investigate', failure['text'])
        self.assertEqual(later['text'], 'Confirm the totals.')
        doc['program']['headline'] = 'Line 1 needs you: Inspect /Users/PRIVATE-HUB/work'
        unknown = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
        self.assertNotIn(b'PRIVATE-HUB', public.encode(unknown))
        self.assertNotIn('Line ', unknown['program']['headline'])
        # A retained headline can outlast the active row and its attention list.
        doc['program'].pop('attention')
        for line in doc['lines'][1:]:
            line['state'] = 'Idle'
        for words in ('Inspect /Users/PRIVATE-HUB/work', 'lead-wait --output\t"/Shared Work/PRIVATE-HUB/log"',
                      'fullHealth failed:\n PRIVATE-HUB/project/pytest.log',
                      'fullHealth   failed: PRIVATE-HUB/project/pytest.log'):
            with self.subTest(historical=words):
                doc['program']['headline'] = 'Line 12 needs you: ' + words
                builder.validate(doc)
                old = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
                self.assertNotIn(b'PRIVATE-HUB', public.encode(old))
                self.assertEqual(old['program']['headline'], 'Check the local program for the next decision.')
        for headline in ('Line 12 needs you: Confirm the totals.', 'Line 12 needs you: lead-wait --output /tmp/wait.json'):
            doc['program']['headline'] = headline
            old = public.project_program(doc, {}, {}, source_fingerprint='a' * 64)
            self.assertEqual(old['program']['headline'], headline)

    def test_the_fixture_and_a_projected_cut_hold_to_the_schema_with_no_local_path_or_address(self) -> None:
        Draft202012Validator(self.SCHEMA).validate(json.loads(self.FIXTURE.read_text()))
        drawn = {'1': {'stories': [{'subject': 'PH-11', 'title': 'Read', 'lane': 'lane-1', 'landed': True,
                                    'landedAt': None, 'extra': 'dropped'}], 'live': 'http://127.0.0.1:8123/', 'opens': 'live'},
                 '2': {'stories': [], 'live': 'http://127.0.0.1:8124/', 'opens': 'preview'}}
        cut = public.project_program(self.doc(), drawn, {'PH-1': 'https://views.example/d/' + 'a' * 64, 'PH-2': None},
                                     source_fingerprint='c' * 64)
        Draft202012Validator(self.SCHEMA).validate(cut)
        said = json.dumps(cut)
        for local in ('/Users/', '127.0.0.1', 'plan-preview', '"path"', '"plan"'):
            self.assertNotIn(local, said)
        self.assertEqual([(line['source'], line['href']) for line in cut['lines']],
                         [('record', 'https://views.example/d/' + 'a' * 64), ('preview', None), ('none', None)])
        self.assertEqual(cut['lines'][0]['stories'], [{'subject': 'PH-11', 'title': 'Read', 'lane': 'lane-1',
                                                       'landed': True, 'landedAt': None, 'handed': False}])
        self.assertEqual(cut['program']['updated'], '2026-12-03T12:00:00Z')
        # A line's lanes' runs travel as the hub draws them, and a line with none has no such field.
        going = [{'story': 'PH-11', 'kind': 'check', 'total': 5, 'done': 3, 'failed': 1, 'check': 'tests.test_pay'},
                 {'story': 'PH-12', 'kind': 'gate'}]
        self.assertNotIn('runs', cut['lines'][0])
        cut = public.project_program(self.doc(), {**drawn, '1': {**drawn['1'], 'runs': going}}, {}, source_fingerprint='c' * 64)
        Draft202012Validator(self.SCHEMA).validate(cut)
        self.assertEqual(cut['lines'][0]['runs'], going)
        with self.assertRaisesRegex(public.ProjectionError, 'snapshot.unknown_field'):
            public.project_program(self.doc(), {**drawn, '1': {**drawn['1'], 'runs': [{**going[0], 'pid': 1}]}}, {}, source_fingerprint='c' * 64)

    def test_a_member_from_another_repository_opens_the_hosted_page_its_row_links_and_carries_its_group(self) -> None:
        """The cross-repository fixture holds to the schema; a projected line keeps its repository, group, who it waits
        on and what it asks, its stories say which are handed off, and it links the hosted page the plan gives it,
        while a page this publisher holds wins over it."""
        Draft202012Validator(self.SCHEMA).validate(json.loads(CROSS_FIXTURE.read_text()))
        public.validate_program(json.loads(CROSS_FIXTURE.read_text()))
        page = 'https://views.example/d/' + 'b' * 64
        doc = self.doc()
        doc['program']['repository'] = 'admin'
        doc['lines'][0].update(group='Foundations', state='Needs you', marks=[{'kind': 'listener'}])
        doc['lines'][1] = {**doc['lines'][1], 'plan': None, 'repository': 'payroll', 'hosted': page, 'group': 'Money',
                           'found': {'source': 'hosted', 'path': '/Users/operator/hub/members/PH-2'}, 'state': 'Waiting',
                           'marks': [{'kind': 'stale', 'since': '2026-12-03T10:00:00Z'}], 'waitingOn': ['Finance'],
                           'stops': [1, 2], 'reviewAligned': False, 'dashed': False}
        doc['program']['attention'] = {
            'needs': [{'rows': [1], 'text': 'Approve the base merge', 'kind': 'question', 'since': None}],
            'waiting': [{'party': 'Finance', 'rows': [2], 'since': '2026-12-03T09:00:00Z'}]}
        drawn = {'2': {'stories': [{'subject': 'PH-21', 'title': 'Queued', 'lane': 'lane-1', 'landed': False,
                                    'landedAt': None, 'handed': True}], 'live': page, 'opens': 'hosted'}}
        cut = public.project_program(doc, drawn, {}, source_fingerprint='c' * 64)
        Draft202012Validator(self.SCHEMA).validate(cut)
        self.assertNotIn('/Users/', json.dumps(cut))
        two = cut['lines'][1]
        self.assertEqual((two['source'], two['href'], two['repository'], two['group'], two['waitingOn'], two['marks']),
                         ('hosted', page, 'payroll', 'Money', ['Finance'],
                          [{'kind': 'stale', 'since': '2026-12-03T10:00:00Z'}]))
        self.assertEqual(two['stories'][0]['handed'], True)
        self.assertEqual((cut['lines'][0]['group'], cut['lines'][0]['marks'], cut['program']['repository']),
                         ('Foundations', [{'kind': 'listener'}], 'admin'))
        # The program's closed count and attention list reach the cut as the hub reads them; no flags or asks do.
        self.assertEqual((cut['program']['closed'], cut['program']['attention']),
                         (doc['program']['closed'], doc['program']['attention']))
        self.assertFalse({'flags', 'asks'} & {name for line in cut['lines'] for name in line})
        held = 'https://views.example/d/' + 'd' * 64
        self.assertEqual(public.project_program(doc, drawn, {'PH-2': held}, source_fingerprint='c' * 64)['lines'][1]
                         ['href'], held)

    def test_a_document_an_earlier_build_wrote_projects_with_its_closed_count_and_no_attention(self) -> None:
        doc = self.doc()
        for name in ('closed', 'attention'):
            doc['program'].pop(name)
        for line in doc['lines']:
            line.pop('marks')
            line['flags'] = []
        doc['lines'][0].update(state='Running', flags=['Waiting'], asks='Approve')
        cut = public.project_program(doc, {}, {}, source_fingerprint='c' * 64)
        Draft202012Validator(self.SCHEMA).validate(cut)
        self.assertEqual((cut['program']['closed'], cut['program']['attention']), ([0, 3], {'needs': [], 'waiting': []}))
        self.assertEqual([(line['state'], line['marks']) for line in cut['lines']],
                         [('Running', []), ('Ready', []), ('Proposed', [])])

    def test_the_new_cut_and_an_older_one_both_hold_to_the_schema(self) -> None:
        new, older = json.loads(self.FIXTURE.read_text()), json.loads(CROSS_FIXTURE.read_text())
        self.assertIn('attention', new['program'])
        self.assertNotIn('attention', older['program'])
        self.assertIn('Running', {line['state'] for line in older['lines']})
        for cut in (new, older):
            public.validate_program(cut)
        refused = copy.deepcopy(new)
        refused['program']['attention']['waiting'].append({'party': 'Finance', 'rows': [], 'since': None})
        with self.assertRaises(public.ProjectionError):
            public.validate_program(refused)
        refused = copy.deepcopy(new)
        refused['lines'][0]['marks'] = [{'kind': 'late'}]
        with self.assertRaises(public.ProjectionError):
            public.validate_program(refused)

    def test_release_readiness_reaches_the_cut_as_the_hub_holds_it_without_a_local_address_or_a_secret(self) -> None:
        """A hub's readiness reaches its public cut whole, an error's last line naming a local address left out of its
        item, and the configured secrets refused in it as anywhere in the cut; a document without it projects none."""
        self.assertNotIn('ready', public.project_program(self.doc(), {}, {}, source_fingerprint='c' * 64)['program'])
        doc = self.doc()
        doc['program']['ready'] = {
            'state': 'failing', 'base': 'integrate/hub', 'default': 'main', 'behind': 2, 'at': '2026-12-03T11:00:00Z',
            'items': [{'kind': 'conflict', 'name': 'skills/a/SKILL.md', 'why': None},
                      {'kind': 'build', 'name': 'linear', 'why': 'release.source_validation: source corpus is invalid'},
                      {'kind': 'suite', 'name': 'fullHealth', 'why': 'FAILED /Users/operator/repo/tests/test_x.py'}],
            'resolved': ['docs/plans/p/epic-1.md']}
        cut = public.project_program(doc, {}, {}, source_fingerprint='c' * 64)
        Draft202012Validator(self.SCHEMA).validate(cut)
        expected = copy.deepcopy(doc['program']['ready'])
        expected['items'][2]['why'] = None
        self.assertEqual(cut['program']['ready'], expected)
        self.assertNotIn('/Users/', json.dumps(cut))
        # The hub's own document keeps the line: only its public cut leaves it out.
        self.assertEqual(doc['program']['ready']['items'][2]['why'], 'FAILED /Users/operator/repo/tests/test_x.py')
        with self.assertRaises(public.ProjectionError) as secret:
            public.project_program(doc, {}, {}, source_fingerprint='c' * 64, secret_values=['source corpus'])
        self.assertEqual(str(secret.exception), 'snapshot.configured_secret')
        unchecked = {'state': 'unchecked', 'base': None, 'default': None, 'behind': None, 'at': None, 'items': [],
                     'resolved': []}
        doc['program']['ready'] = unchecked
        self.assertEqual(public.project_program(doc, {}, {}, source_fingerprint='c' * 64)['program']['ready'], unchecked)
        for change in (lambda ready: ready.update(state='green'), lambda ready: ready.update(behind=-1),
                       lambda ready: ready['items'].append({'kind': 'lint', 'name': 'x', 'why': None}),
                       lambda ready: ready.update(base='b' * 256), lambda ready: ready.update(extra=True)):
            refused = copy.deepcopy(cut)
            change(refused['program']['ready'])
            with self.subTest(ready=refused['program']['ready']), self.assertRaises(public.ProjectionError):
                public.validate_program(refused)

    def test_a_member_link_is_a_hosted_delivery_page_or_nothing(self) -> None:
        held = {'PH-1': 'https://views.example/d/' + 'a' * 64}
        for link in ('http://views.example/d/' + 'a' * 64, 'https://views.example/p/' + 'a' * 64,
                     'https://user@views.example/d/' + 'a' * 64, 'https://views.example/d/' + 'a' * 64 + '?x=1',
                     'http://127.0.0.1:8123/'):
            with self.subTest(link=link), self.assertRaises(public.ProjectionError):
                public.project_program(self.doc(), {}, {'PH-1': link}, source_fingerprint='c' * 64)
        self.assertEqual(public.project_program(self.doc(), {}, held, source_fingerprint='c' * 64)['lines'][0]['href'],
                         held['PH-1'])

    def test_the_validator_refuses_what_the_viewer_refuses(self) -> None:
        good = json.loads(self.FIXTURE.read_text())
        public.validate_program(good)
        def changed(change):
            value = copy.deepcopy(good)
            change(value)
            return value
        cases = {
            'snapshot.unknown_field': lambda v: v['lines'][0].update(path='/Users/operator/state'),
            'snapshot.credential_field': lambda v: v['lines'][0]['stories'][0].update(token='x'),
            'snapshot.const': lambda v: v.update(schemaVersion='hosted-program-snapshot/0'),
            'snapshot.pattern': lambda v: v['lines'][0].update(href='http://127.0.0.1:8123/'),
            'snapshot.enum': lambda v: v['program'].update(state='Finished'),
        }
        for code, change in cases.items():
            with self.subTest(code=code), self.assertRaises(public.ProjectionError) as refused:
                public.validate_program(changed(change))
            self.assertEqual(str(refused.exception), code)
        with self.assertRaises(public.ProjectionError) as secret:
            public.validate_program(good, secret_values=['Admin data layer'])
        self.assertEqual(str(secret.exception), 'snapshot.configured_secret')
