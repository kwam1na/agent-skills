"""Portable publisher boundaries using a local receiver, never Cloudflare proof."""
from __future__ import annotations
import collections
import copy
import contextlib
import io
import signal
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import threading
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from pathlib import Path
from unittest import mock
from tests.delivery_views_fixtures import render, views_common
from tests.quiet_git import quieten

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'skills/delivery-views/scripts/hosted.py'
spec = importlib.util.spec_from_file_location('hosted', SCRIPT)
hosted = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosted)
TOKEN = 'SYNTHETIC_PUBLISHER_CANARY_' + 'a' * 30
CFG = {'spec':'delivery-views-config/1', 'hosted': {'origin':'https://deliveries.example.com',
       'repositoryId':'repo_A','tokenEnv':'FIXTURE_PUBLISH_TOKEN'}}
VALID = json.loads((ROOT/'tests/fixtures/delivery-views/hosted/valid-dissent-markup.json').read_text())

class FakeAPI:
    def __init__(self): self.session_value=None; self.calls=[]; self.lose=False; self.code=None
    def __call__(self, method, operation, body=None, headers=None):
        self.calls.append((method,operation,body,headers))
        if self.code: raise hosted.PublishError(self.code, transient=False)
        if operation=='status':
            if self.session_value is None: raise hosted.PublishError('not_found')
            return copy.deepcopy(self.session_value)
        if operation=='session':
            request=json.loads(body)
            if self.session_value is None:
                self.session_value={'protocolVersion':hosted.PROTOCOL,'deliveryKey':request['deliveryKey'],
                    'ownerId':request['ownerId'],'epoch':1,'sequence':0,'leaseUntil':10**15,'receipt':None}
            elif request['mode']=='resume':
                self.session_value.update(epoch=self.session_value['epoch']+1,sequence=0,leaseUntil=10**15)
            answer=copy.deepcopy(self.session_value)
        elif operation=='snapshots':
            payload=json.loads(body);epoch=int(headers['X-Writer-Epoch']);seq=int(headers['X-Snapshot-Sequence'])
            receipt={'protocolVersion':hosted.PROTOCOL,'rendererVersion':headers['X-Renderer-Version'],'epoch':epoch,'sequence':seq,
                'digest':hashlib.sha256(body).hexdigest(),'sourceFingerprint':payload['sourceFingerprint'],
                'publishedAt':1000+seq,'sourceConfirmedAt':1000+seq}
            self.session_value.update(sequence=seq,receipt=receipt)
            answer=receipt
        elif operation=='confirm':
            answer={'protocolVersion':hosted.PROTOCOL,'sourceConfirmedAt':2000,
                'leaseUntil':10**15,'receipt':self.session_value['receipt']}
        if self.lose: self.lose=False; raise hosted.PublishError('transport',transient=True)
        return copy.deepcopy(answer)

class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.state=self.root/'state';self.state.mkdir()
        self.config=views_common.validate_config(CFG);self.api=FakeAPI()
        self.publisher=hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
    def test_initial_publish_exact_bytes_and_fresh_confirmation(self):
        self.publisher.step(lambda:copy.deepcopy(VALID))
        snapshot=next(call for call in self.api.calls if call[1]=='snapshots')
        self.assertEqual(snapshot[3]['X-Snapshot-Digest'],hashlib.sha256(snapshot[2]).hexdigest())
        first=copy.deepcopy(self.publisher.identity)
        self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(self.api.calls[-1][1],'confirm')
        self.assertEqual(self.publisher.identity['publicId'],first['publicId'])
        encoded=''.join(p.read_text() for p in self.state.glob('*.json'))
        self.assertNotIn(TOKEN,encoded)
    def test_a_program_publisher_sends_its_own_renderer_and_contract_and_refuses_the_other_kind(self):
        program=json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text())
        (self.root/'program').mkdir()
        publisher=hosted.Publisher(self.root/'program',self.config['hosted'],'program.admin',FakeAPI(),kind='program')
        publisher.step(lambda:copy.deepcopy(program))
        sent=next(call for call in publisher.api.calls if call[1]=='snapshots')
        self.assertEqual((sent[3]['X-Renderer-Version'],json.loads(sent[2])['schemaVersion']),
                         ('program-hub/1','hosted-program-snapshot/1'))
        self.assertEqual(publisher.identity['receipt']['rendererVersion'],'program-hub/1')
        publisher.step(lambda:copy.deepcopy(program))
        self.assertEqual(publisher.api.calls[-1][1],'confirm')
        # Neither kind sends the other's cut: each is refused before anything leaves.
        before=len(publisher.api.calls)
        with self.assertRaises(hosted.PublishError) as refused:publisher.step(lambda:copy.deepcopy(VALID))
        self.assertTrue(refused.exception.code.startswith('snapshot.'))
        self.assertEqual([call[1] for call in publisher.api.calls[before:]],['status'])
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(program))
        self.assertFalse(any(call[1]=='snapshots' for call in self.api.calls))
        # A program's identity read back as a delivery's is refused: its receipt names the program renderer.
        with self.assertRaises(hosted.PublishError) as mixed:hosted.Publisher(self.root/'program',self.config['hosted'],'program.admin',FakeAPI(),kind='delivery')
        # Named by its key, a hub's publisher is the program kind without being told, and its status names its /p/ page.
        self.assertEqual(hosted.Publisher(self.root/'program',self.config['hosted'],'program.admin',FakeAPI()).renderer,'program-hub/1')
        hosted.atomic(self.root/'program'/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'current',
            'sourceConfirmedAt':1,'receipt':publisher.identity['receipt']})
        said=hosted.status(self.root/'program',self.config['hosted'],'program.admin')
        self.assertEqual(said['url'],self.config['hosted']['origin']+'/p/'+publisher.identity['publicId'])
        self.assertEqual(mixed.exception.code,'identity_corrupt')
        with self.assertRaises(hosted.PublishError) as kind:hosted.Publisher(self.root/'other',self.config['hosted'],'program.admin',FakeAPI(),kind='hub')
        self.assertEqual(kind.exception.code,'kind_invalid')
    def test_lost_ack_restart_reconciles_without_duplicate_or_false_freshness(self):
        self.publisher.step(lambda:copy.deepcopy(VALID))
        changed=copy.deepcopy(VALID);changed['sourceFingerprint']='b'*64
        self.api.lose=True
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:changed)
        restarted=hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        def failed():raise hosted.PublishError('source_changed',transient=True)
        before=len([c for c in self.api.calls if c[1] in ('snapshots','confirm')])
        with self.assertRaises(hosted.PublishError):restarted.step(failed)
        after=len([c for c in self.api.calls if c[1] in ('snapshots','confirm')])
        self.assertEqual(before,after)
        self.assertIsNone(restarted.identity['pending'])
        self.assertEqual(restarted.identity['receipt']['sourceFingerprint'],'b'*64)
    def test_expiry_requires_explicit_resume_and_fencing_never_reacquires(self):
        self.publisher.step(lambda:copy.deepcopy(VALID));self.api.session_value['leaseUntil']=1
        with self.assertRaisesRegex(hosted.PublishError,'resume_required'):self.publisher.step(lambda:copy.deepcopy(VALID))
        self.publisher.step(lambda:copy.deepcopy(VALID),resume=True)
        self.assertEqual(self.publisher.identity['epoch'],2)
        self.api.session_value['ownerId']='f'*64
        before=len([c for c in self.api.calls if c[1]=='session'])
        for resume in (False,True):
            with self.assertRaisesRegex(hosted.PublishError,'writer_fenced'):self.publisher.step(lambda:copy.deepcopy(VALID),resume=resume)
        self.assertEqual(before,len([c for c in self.api.calls if c[1]=='session']))
    def test_a_hub_resumes_its_own_expired_lease_but_never_another_owners(self):
        program=json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text())
        (self.root/'program').mkdir();api=FakeAPI()
        publisher=hosted.Publisher(self.root/'program',self.config['hosted'],'program.admin',api)
        publisher.step(lambda:copy.deepcopy(program))
        # The viewer was redeployed: the lease lapsed with nobody else holding it. The next pass resumes and publishes.
        api.session_value['leaseUntil']=1
        changed=copy.deepcopy(program);changed['sourceFingerprint']='c'*64
        publisher.step(lambda:changed)
        self.assertEqual((publisher.identity['epoch'],publisher.identity['receipt']['sourceFingerprint']),(2,'c'*64))
        self.assertEqual([json.loads(c[2])['mode'] for c in api.calls if c[1]=='session'],['acquire','resume'])
        # Another owner's session is never taken, expired or not.
        api.session_value.update(ownerId='f'*64,leaseUntil=1)
        before=len([c for c in api.calls if c[1]=='session'])
        with self.assertRaisesRegex(hosted.PublishError,'writer_fenced'):publisher.step(lambda:copy.deepcopy(program))
        self.assertEqual(before,len([c for c in api.calls if c[1]=='session']))
    def test_corrupt_mismatched_sidecars_and_secret_payloads_never_overwrite(self):
        self.publisher.step(lambda:copy.deepcopy(VALID));saved=(self.state/hosted.IDENTITY).read_bytes()
        with self.assertRaises(hosted.PublishError):hosted.Publisher(self.state,self.config['hosted'],'OTHER',self.api)
        self.assertEqual((self.state/hosted.IDENTITY).read_bytes(),saved)
        bad=copy.deepcopy(VALID);bad['view']['title']=TOKEN
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:bad)
        self.assertEqual((self.state/hosted.IDENTITY).read_bytes(),saved)
        (self.state/hosted.IDENTITY).write_text('{}')
        with self.assertRaisesRegex(hosted.PublishError,'identity_corrupt'):hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
        self.assertEqual((self.state/hosted.IDENTITY).read_text(),'{}')
        for raw in ('null','[]','true','0','""'):
            (self.state/hosted.IDENTITY).write_text(raw)
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(hosted.PublishError,'identity_corrupt'):
                    hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
                self.assertEqual((self.state/hosted.IDENTITY).read_text(),raw)
    def test_scheduler_bounded_debounce_backoff_and_one_inflight(self):
        schedule=hosted.Schedule(0)
        for at in range(11):schedule.changed(at)
        self.assertTrue(schedule.due(10))
        self.assertFalse(schedule.due(9))
        schedule.completed(10)
        self.assertFalse(schedule.due(39));self.assertTrue(schedule.due(40))
        delays=[hosted.retry_delay(n,lambda:0.5) for n in range(10)]
        self.assertEqual(delays[0],2);self.assertLessEqual(max(delays),60)
        self.assertGreaterEqual(hosted.retry_delay(0,lambda:0),2)
    def test_lost_acquisition_and_explicit_resume_acknowledgements_reconcile(self):
        self.api.lose=True
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID))
        public_id=self.publisher.identity['publicId']
        self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(self.publisher.identity['publicId'],public_id)
        self.api.session_value['leaseUntil']=1;self.api.lose=True
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID),resume=True)
        restarted=hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
        restarted.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(restarted.identity['epoch'],2)
        self.assertEqual(len([c for c in self.api.calls if c[1]=='session']),2)
    def test_malformed_identity_receipts_and_pending_bytes_are_not_adopted(self):
        self.publisher.step(lambda:copy.deepcopy(VALID))
        saved=(self.state/hosted.IDENTITY).read_bytes()
        for field,value in [('sessionRequest','malformed'),('epoch',None),('unexpected',TOKEN),('receipt',{'digest':'a'*64})]:
            bad=json.loads(saved);bad[field]=value;hosted.atomic(self.state/hosted.IDENTITY,bad)
            before=(self.state/hosted.IDENTITY).read_bytes()
            with self.subTest(field=field):
                with self.assertRaises(hosted.PublishError):hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
                self.assertEqual((self.state/hosted.IDENTITY).read_bytes(),before)
        (self.state/hosted.IDENTITY).write_bytes(saved)
        bad=copy.deepcopy(self.api.session_value);bad['receipt']['sequence']=999
        self.api.session_value=bad
        with self.assertRaisesRegex(hosted.PublishError,'session_invalid'):self.publisher.step(lambda:copy.deepcopy(VALID))

    def test_interrupted_pending_replacement_recovers_old_pointer_and_identity(self):
        original_api=self.api
        def reject(method,operation,body=None,headers=None):
            if operation=='snapshots':raise hosted.PublishError('temporarily_unavailable',transient=True)
            return original_api(method,operation,body,headers)
        self.publisher.api=reject
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID))
        old=(self.state/hosted.IDENTITY).read_bytes();public_id=self.publisher.identity['publicId']
        changed=copy.deepcopy(VALID);changed['sourceFingerprint']='c'*64
        original_atomic=hosted.atomic
        def interrupted(path,value):
            if path.name==hosted.IDENTITY and value.get('pending',{}).get('digest')==hashlib.sha256(hosted.public.encode(changed)).hexdigest():
                raise OSError('fixture interruption between pending body and identity pointer')
            return original_atomic(path,value)
        with mock.patch.object(hosted,'atomic',side_effect=interrupted):
            with self.assertRaises(OSError):self.publisher.step(lambda:changed)
        self.assertEqual((self.state/hosted.IDENTITY).read_bytes(),old)
        restarted=hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
        restarted.step(lambda:changed)
        self.assertEqual(restarted.identity['publicId'],public_id)
        self.assertEqual(restarted.identity['receipt']['sourceFingerprint'],'c'*64)

    def test_otherwise_valid_pending_body_corruption_is_rejected_before_transport(self):
        self.api.lose=True
        # First ambiguity occurs during acquisition; finish acquisition, then lose
        # the snapshot acknowledgement to leave a real persisted pending body.
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID))
        self.api.lose=True
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID))
        identity=(self.state/hosted.IDENTITY).read_bytes()
        pending=self.publisher.pending_path(self.publisher.identity['pending']['digest'])
        hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
        payload=json.loads(pending.read_bytes());payload['view']['title']='Otherwise valid changed title'
        self.assertEqual(payload['sourceFingerprint'],VALID['sourceFingerprint']);hosted.public.validate(payload)
        pending.write_bytes(hosted.public.encode(payload));tampered=pending.read_bytes();calls=len(self.api.calls)
        with self.assertRaisesRegex(hosted.PublishError,'identity_corrupt'):
            hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api)
        self.assertEqual(len(self.api.calls),calls);self.assertEqual((self.state/hosted.IDENTITY).read_bytes(),identity)
        self.assertEqual(pending.read_bytes(),tampered)

    def test_disappearance_after_status_or_collection_prevents_later_mutations(self):
        live=[True];calls=[]
        def api(method,operation,body=None,headers=None):
            calls.append(operation)
            if operation=='status':live[0]=False;raise hosted.PublishError('not_found')
            return self.api(method,operation,body,headers)
        self.publisher.api=api;self.publisher.alive=lambda:live[0]
        with self.assertRaisesRegex(hosted.PublishError,'source_missing'):self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(calls,['status'])
        live[0]=True;self.publisher.api=self.api
        def disappear():live[0]=False;return copy.deepcopy(VALID)
        with self.assertRaisesRegex(hosted.PublishError,'source_missing'):self.publisher.step(disappear)
        self.assertFalse(any(call[1] in ('snapshots','confirm') for call in self.api.calls))

    def test_conflicting_surviving_request_reconciles_and_allocates_a_new_sequence(self):
        collided=[False]
        def race(method,operation,body=None,headers=None):
            if operation=='snapshots' and not collided[0]:
                collided[0]=True
                older=json.loads(body);older['sourceFingerprint']='e'*64
                older_bytes=hosted.public.encode(older)
                self.api(method,operation,older_bytes,{**headers,'X-Snapshot-Digest':hashlib.sha256(older_bytes).hexdigest()})
                raise hosted.PublishError('sequence_conflict')
            return self.api(method,operation,body,headers)
        self.publisher.api=race
        with self.assertRaisesRegex(hosted.PublishError,'sequence_reconcile') as error:self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertTrue(error.exception.transient)
        self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(self.publisher.identity['sequence'],2)
        self.assertEqual(self.publisher.identity['receipt']['sourceFingerprint'],VALID['sourceFingerprint'])
        self.assertEqual(len([call for call in self.api.calls if call[1]=='session']),1)

    def test_a_refused_cut_names_the_projection_code_in_the_retried_status(self):
        def refuse():raise hosted.public.ProjectionError('snapshot.credential_field')
        with self.assertRaisesRegex(hosted.PublishError,'^snapshot.credential_field$') as caught:self.publisher.step(refuse)
        self.assertTrue(caught.exception.transient)
        bad=copy.deepcopy(VALID);bad['document']['state']['meta']['token']='a credential'
        with self.assertRaisesRegex(hosted.PublishError,'^snapshot.credential_field$'):self.publisher.step(lambda:bad)
        # A code the projection does not define, and every other unavailable source, stays generic.
        for error in (hosted.public.ProjectionError('/Users/operator/private'),OSError('x')):
            def fail(error=error):raise error
            with self.subTest(error=error),self.assertRaisesRegex(hosted.PublishError,'^source_unavailable$'):
                self.publisher.step(fail)
        args=SimpleNamespace(config='views.json',binding='binding.json',state_dir=str(self.state),key='APP-1')
        inputs=views_common.Inputs(self.root,self.config,{},self.state)
        for answer,code in (({'refused':'snapshot.credential_field'},'^snapshot.credential_field$'),
                            ({'refused':'TOKEN-shaped words'},'^source_unavailable$'),({'refused':7},'^source_unavailable$')):
            with self.subTest(answer=answer),mock.patch.object(hosted.views,'run_json',return_value=answer), \
                 self.assertRaisesRegex(hosted.PublishError,code):hosted.child_collect(args,inputs)
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'retrying','code':'snapshot.credential_field'})
        self.assertEqual(hosted.status(self.state,self.config['hosted'],'APP-1')['code'],'snapshot.credential_field')
        # The collect child answers a refusal with the code alone.
        with mock.patch.object(hosted,'load_inputs',return_value=SimpleNamespace(state_directory=self.state,config=self.config)), \
             mock.patch.object(hosted,'collect',side_effect=hosted.public.ProjectionError('snapshot.credential_field')),mock.patch('builtins.print') as printed:
            self.assertEqual(hosted.main(['collect','--config','views.json','--binding','binding.json',
                                          '--state-dir',str(self.state),'--key','APP-1']),0)
        self.assertEqual(json.loads(printed.call_args.args[0]),{'refused':'snapshot.credential_field'})
class MemberHubKickTests(unittest.TestCase):
    """A member's watcher pass publishes its program's hub, the plan's fourth trigger: it starts the hub's publish in
    the background when the hub's own watcher isn't running and the hub hasn't published its Complete cut, at most
    once a minute, with the publishing credential and its output in the hub's log."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.hub=self.root/'program'/'admin'
        self.arguments=SimpleNamespace(hub_folder=str(self.hub),hub_root=str(self.root),hub_command=json.dumps(['publish','hub']))
        self.inputs=SimpleNamespace(config={'scrubEnv':['SCRUBBED'],'hosted':CFG['hosted']},binding={})
    def kick(self,last=None,**arguments):
        started=[]
        with mock.patch.object(hosted.subprocess,'Popen',side_effect=lambda argv,**kw:started.append((argv,kw))), \
                mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'SCRUBBED':'x'}):
            when=hosted.kick_hub(SimpleNamespace(**{**vars(self.arguments),**arguments}),self.inputs,last)
        return when,started
    def test_a_member_pass_starts_the_hubs_publish_when_its_watcher_is_down(self):
        when,started=self.kick()
        (argv,kw),=started
        self.assertEqual((argv,kw['cwd'],kw['start_new_session']),(['publish','hub'],str(self.root),True))
        self.assertEqual((kw['env']['FIXTURE_PUBLISH_TOKEN'],'SCRUBBED' in kw['env']),(TOKEN,False))
        self.assertEqual((kw['stdout'].name,kw['stderr']),(str(self.hub/hosted.HUB_LOG),hosted.subprocess.STDOUT))
        # Within the minute nothing more starts; after it, a pass starts it again.
        self.assertEqual(self.kick(last=when)[1],[])
        self.assertEqual(len(self.kick(last=when-hosted.HUB_KICK_SECONDS)[1]),1)
    def test_a_running_hub_a_complete_hub_or_no_program_starts_nothing(self):
        with mock.patch.object(hosted,'locked',return_value=True),mock.patch.object(hosted,'process_matches',return_value=True):
            self.hub.mkdir(parents=True);hosted.atomic(self.hub/hosted.OWNER,{'pid':2,'started':'x','scriptDigest':'a','generation':'b'})
            self.assertEqual(self.kick()[1],[])
        # A hub whose watcher died leaves its owner record behind: a member's pass starts it all the same.
        for lock_held,matches in ((False,True),(True,False)):
            with self.subTest(lock_held=lock_held,matches=matches), mock.patch.object(hosted,'locked',return_value=lock_held), \
                    mock.patch.object(hosted,'process_matches',return_value=matches):
                self.assertEqual(len(self.kick()[1]),1)
        (self.hub/hosted.OWNER).unlink()
        hosted.atomic(self.hub/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'final-published'})
        self.assertEqual(self.kick()[1],[])
        (self.hub/hosted.STATUS).unlink()
        for missing in ({'hub_folder':None},{'hub_command':None},{'hub_command':'not json'},{'hub_command':'[1]'}):
            with self.subTest(**{k:str(v) for k,v in missing.items()}):
                self.assertEqual(self.kick(**missing),(None,[]))


class ConfigTests(unittest.TestCase):
    def test_explicit_origins_and_environment_names_fail_closed(self):
        self.assertIsNone(views_common.validate_config({'spec':'delivery-views-config/1'})['hosted'])
        self.assertEqual(views_common.validate_config(CFG)['hosted'],CFG['hosted'])
        for origin in ['http://example.com','https://user:pass@example.com','https://example.com/path',
                       'https://example.com?x=1','https://example.com#x','https://example.com?','https://example.com#','https://example.com\\@evil.com',
                       'https://example.com\n','https://{host}','https://127.0.0.1:443']:
            bad=copy.deepcopy(CFG);bad['hosted']['origin']=origin
            with self.subTest(origin=origin):
                with self.assertRaises(views_common.ConfigError):views_common.validate_config(bad)
        for field,value in [('repositoryId','../other'),('tokenEnv','TOKEN=value'),('unknown',True)]:
            bad=copy.deepcopy(CFG);bad['hosted'][field]=value
            with self.assertRaises(views_common.ConfigError):views_common.validate_config(bad)


class BuildAssetsTests(unittest.TestCase):
    """The hosted build adapts the corpus renderer to its store; the page's own mechanics stay the page's."""
    BUILD = ROOT / 'hosted/delivery-viewer/scripts/build-assets.mjs'

    @staticmethod
    def scroll_writes(source):
        return [word for word in ('hostedY', 'scrollTo', 'scrollY', 'scrollIntoView') if word in source]

    def test_the_build_makes_no_chapter_of_its_own(self):
        source = self.BUILD.read_text(encoding='utf-8')
        hand_built = [word for word in ('el("section", "chapter', 'chapter-plan arrived') if word in source]
        self.assertEqual(hand_built, [], 'a chapter is made by the page (chapter("plan") in line-map.js), watched and arriving like the others')
        planted = source + '\n// var section = el("section", "chapter chapter-plan arrived");\n'
        self.assertEqual([word for word in ('el("section", "chapter', 'chapter-plan arrived') if word in planted],
                         ['el("section", "chapter', 'chapter-plan arrived'])

    def test_the_build_keeps_no_scroll_of_its_own(self):
        source = self.BUILD.read_text(encoding='utf-8')
        self.assertEqual(self.scroll_writes(source), [],
                         'the page keeps the reader\'s place itself, through page.redraw in page.js; no hosted patch should')
        # A scroll restore planted back in the build is found.
        planted = source + '\n// var hostedY = scrollY; scrollTo({top: hostedY});\n'
        self.assertEqual(self.scroll_writes(planted), ['hostedY', 'scrollTo', 'scrollY'])


class ReceiverTests(unittest.TestCase):
    """Real loopback HTTP exercises exact transport bytes and redirect handling."""
    run_quietly=True
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.state=Path(self.temp.name);self.api=FakeAPI();self.mode='normal';self.observed=[]
        # A viewer with the program type takes a hub's cuts too; one without refuses its renderer, as a viewer
        # deployed before the type does. `renderers` records each commit's and confirmation's.
        self.programs=False;self.renderers=[]
        fixture=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):self.handle_api()
            def do_POST(self):self.handle_api()
            def handle_api(self):
                body=self.rfile.read(int(self.headers.get('Content-Length',0))) or None
                operation=self.path.rsplit('/',1)[-1];fixture.observed.append((operation,self.headers.get('Authorization'),body))
                if fixture.mode=='redirect':
                    self.send_response(302);self.send_header('Location',fixture.origin+'/leak');self.end_headers();return
                if fixture.mode=='oversize':answer={'padding':'x'*(hosted.MAX_RESPONSE+1)}
                else:
                    if operation in ('snapshots','confirm'):
                        fixture.renderers.append(self.headers.get('X-Renderer-Version'))
                        if self.headers.get('X-Renderer-Version') not in ('delivery-line-map/3',*(('program-hub/1',) if fixture.programs else ())):
                            self.send_response(422);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{"error":"unsupported_renderer"}');return
                        if operation=='snapshots' and self.headers.get('X-Snapshot-Digest')!=hashlib.sha256(body).hexdigest():
                            self.send_error(422);return
                    try:answer=fixture.api(self.command,operation,body,self.headers)
                    except hosted.PublishError as error:
                        self.send_response(401 if error.code=='unauthorized' else 404)
                        self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps({'error':error.code}).encode());return
                    if isinstance(answer,dict) and 'protocolVersion' in answer:
                        answer['protocolVersion']='hosted-delivery-api/1'
                        if 'rendererVersion' in answer:answer['rendererVersion']=self.headers.get('X-Renderer-Version') or 'delivery-line-map/3'
                        if answer.get('receipt'):
                            answer['receipt']['protocolVersion']='hosted-delivery-api/1'
                if fixture.mode=='lost' and operation=='snapshots':
                    fixture.mode='normal';self.connection.shutdown(socket.SHUT_RDWR);self.connection.close();return
                self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(answer).encode())
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.origin=f'http://127.0.0.1:{self.server.server_port}'
        config=views_common.validate_config(CFG)['hosted']
        self.publisher=hosted.Publisher(self.state,config,'APP-1',secret_values=[TOKEN])
        self.transport=hosted.Transport(self.origin,'repo_A',self.publisher.identity['publicId'],TOKEN,allow_loopback=True)
        self.publisher.api=self.transport
    def test_actual_lost_response_reconciles_and_confirmation_is_fresh_collection_only(self):
        self.mode='lost'
        with self.assertRaises(hosted.PublishError):self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertIsNotNone(self.publisher.identity['pending'])
        def changed():raise hosted.PublishError('source_changed',transient=True)
        with self.assertRaises(hosted.PublishError):self.publisher.step(changed)
        self.assertIsNone(self.publisher.identity['pending'])
        self.assertEqual([op for op,_,_ in self.observed].count('snapshots'),1)
        self.assertNotIn('confirm',[op for op,_,_ in self.observed])
        self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(self.observed[-1][0],'confirm')
        for _,auth,body in self.observed:
            self.assertEqual(auth,'Bearer '+TOKEN)
            self.assertNotIn(TOKEN,repr(body))
    def test_redirect_oversize_and_permanent_errors_never_echo_or_forward(self):
        self.mode='redirect'
        with self.assertRaisesRegex(hosted.PublishError,'redirect_refused'):self.transport('GET','status')
        self.assertEqual(len(self.observed),1)
        self.mode='oversize'
        with self.assertRaisesRegex(hosted.PublishError,'response_oversize'):self.transport('GET','status')
        self.mode='normal';self.api.code='unauthorized'
        with self.assertRaises(hosted.PublishError) as error:self.transport('GET','status')
        self.assertEqual(str(error.exception),'unauthorized');self.assertFalse(error.exception.transient)
        with self.assertRaises(hosted.PublishError):hosted.Transport(self.origin,'repo_A','a'*64,TOKEN)

    def test_actual_request_cli_child_reaches_receiver_with_literal_protocol(self):
        (self.state/'.git').mkdir();(self.state/'views.json').write_text(json.dumps(CFG))
        (self.state/'binding.json').write_text(json.dumps({'state':{'directory':'.'}}))
        # Substitute only the socket connection inside the real request child.
        # Production origin validation, dispatch, headers and receipt parsing all
        # execute unchanged; no HTTP production-config exception is introduced.
        (self.state/'sitecustomize.py').write_text(
            'import http.client\nReal=http.client.HTTPConnection\n'
            f'def fixture(host,port=None,timeout=None,context=None):\n assert host=="deliveries.example.com"\n return Real("127.0.0.1",{self.server.server_port},timeout=timeout)\n'
            'http.client.HTTPSConnection=fixture\n')
        args=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1')
        inputs=views_common.Inputs(self.state,views_common.validate_config(CFG),{'state':{'directory':'.'}},self.state)
        self.publisher.api=hosted.child_transport(args,inputs)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'PYTHONPATH':str(self.state)}):
            result=self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(result['receipt']['protocolVersion'],'hosted-delivery-api/1')
        self.assertEqual(result['receipt']['rendererVersion'],'delivery-line-map/3')
        self.assertEqual(result['receipt']['digest'],hashlib.sha256(hosted.public.encode(VALID)).hexdigest())
        self.assertEqual([call[0] for call in self.observed],['status','session','snapshots'])
        self.assertEqual(hosted.CHILDREN,set())


    def test_a_request_child_imports_neither_the_renderer_nor_the_projection(self):
        """A request child sends bytes and reads the answer. Only an upload, which checks the pending cut it sends against
        the projection as before, imports the projection and the page's renderer: a status call, a session and a
        confirmation, which an idle watcher sends, import neither, whose compiling cost each child more than its
        request did. Its watcher's steps still publish and then confirm."""
        (self.state/'.git').mkdir();(self.state/'views.json').write_text(json.dumps(CFG))
        (self.state/'binding.json').write_text(json.dumps({'state':{'directory':'.'}}))
        modules=self.state/'modules';modules.mkdir()
        (self.state/'sitecustomize.py').write_text(
            'import atexit,http.client,json,os,sys\nReal=http.client.HTTPConnection\n'
            f'def fixture(host,port=None,timeout=None,context=None):\n assert host=="deliveries.example.com"\n return Real("127.0.0.1",{self.server.server_port},timeout=timeout)\n'
            'http.client.HTTPSConnection=fixture\n'
            f'atexit.register(lambda:open(os.path.join({str(modules)!r},str(os.getpid())),"w").write(json.dumps(sorted(sys.modules))))\n')
        args=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1')
        inputs=views_common.Inputs(self.state,views_common.validate_config(CFG),{'state':{'directory':'.'}},self.state)
        self.publisher.api=hosted.child_transport(args,inputs)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'PYTHONPATH':str(self.state)}):
            result=self.publisher.step(lambda:copy.deepcopy(VALID))
            self.publisher.step(lambda:copy.deepcopy(VALID))
        self.assertEqual(result['receipt']['digest'],hashlib.sha256(hosted.public.encode(VALID)).hexdigest())
        self.assertEqual([call[0] for call in self.observed],['status','session','snapshots','status','confirm'])
        imported=[sorted(set(json.loads(path.read_text()))&{'render','public_projection'}) for path in modules.iterdir()]
        self.assertEqual(sorted(imported),[[]]*4+[['public_projection','render']])

class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.state=self.root/'state';self.state.mkdir()
        self.config=views_common.validate_config(CFG)
        self.document=render.review_state.initial_state('Portable delivery')
        self.document['planned']=[{'subject':'APP-1','title':'Work','lane':None,'stage':'building'}]
        self.write_state();(self.state/'journal.jsonl').write_text('')
        self.inputs=views_common.Inputs(self.root,self.config,{'state':{'publishers':[{'argv':['should-never-run']}] }},self.state)
    def write_state(self):
        render.review_state._write_atomically(self.state/'state.json',json.dumps(self.document))
    def test_a_member_cut_carries_its_hub_only_once_that_same_viewer_accepted_the_hubs_own_cut(self):
        """The safety of `view.program` for a viewer deployed before it: the link is taken only from what the hub's
        publisher left once the hub's own cut was accepted, by this same viewer origin, for this same repository. A
        viewer that took the hub takes the field; any other link file is left out."""
        origin,repo=self.config['hosted']['origin'],self.config['hosted']['repositoryId']
        accepted={'protocolVersion':hosted.PROTOCOL,'rendererVersion':'program-hub/1','epoch':1,'sequence':1,'digest':'a'*64,
                  'sourceFingerprint':'b'*64,'publishedAt':1,'sourceConfirmedAt':1}
        link={'spec':'hosted-program-link/1','origin':origin,'repositoryId':repo,'name':'Admin data layer',
              'href':origin+'/p/'+'c'*64,'receipt':accepted}
        alone=hosted.collect(self.inputs)
        self.assertNotIn('program',alone['view'])
        def carried(value):
            hosted.atomic(self.state/hosted.PROGRAM_LINK,value)
            return hosted.collect(self.inputs)['view'].get('program')
        self.assertEqual(carried(link),{'name':'Admin data layer','href':origin+'/p/'+'c'*64})
        for change in ({'origin':'https://older.example.com'},{'repositoryId':'repo_B'},{'receipt':None},
                       {'receipt':{**accepted,'rendererVersion':'delivery-line-map/3'}},
                       {'href':'https://older.example.com/p/'+'c'*64},{'href':origin+'/d/'+'c'*64},
                       {'spec':'hosted-program-link/0'},{'name':''}):
            with self.subTest(change=change):self.assertIsNone(carried({**link,**change}))
        # A link may name the member's neighbours and every member, each linking a hosted delivery page on this viewer or
        # nothing. A link written before them stays good.
        page=origin+'/d/'+'d'*64
        steps={'previous':{'name':'PH-1: One','href':page},'next':{'name':'PH-3: Three','href':None},
               'members':[{'name':'PH-1: One','href':page,'current':False},{'name':'PH-2: Two','href':None,'current':True}]}
        self.assertEqual(carried({**link,**steps}),{'name':'Admin data layer','href':origin+'/p/'+'c'*64,**steps})
        self.assertEqual(carried({**link,'previous':None,'next':None}),
                         {'name':'Admin data layer','href':origin+'/p/'+'c'*64,'previous':None,'next':None})
        for change in ({'previous':{'name':'PH-1','href':origin+'/p/'+'d'*64}},
                       {'next':{'name':'PH-1','href':'https://older.example.com/d/'+'d'*64}},
                       {'next':{'name':'','href':None}},{'previous':{'name':'PH-1'}},
                       {'previous':{'name':'PH-1','href':None,'current':True}},
                       {'members':[{'name':'PH-1','href':None}]},{'members':[{'name':'PH-1','href':None,'current':'yes'}]},
                       {'members':[{'name':'PH-1','href':None,'current':False}]*201},{'members':{}},{'elsewhere':1}):
            with self.subTest(change=change):self.assertIsNone(carried({**link,**change}))
        (self.state/hosted.PROGRAM_LINK).write_text('not json')
        self.assertIsNone(hosted.collect(self.inputs)['view'].get('program'))
        # The link file is part of the record's inventory: adding it is a change the watcher republishes.
        self.assertIn(hosted.PROGRAM_LINK,hosted.selected_files(self.state))
    def test_continuous_fixture_writes_are_valid_at_concurrent_read_boundaries(self):
        """Read while a writer is open and before each rename, without a timing race."""
        target=self.state/'state.json';observed=[];errors=[]
        original_write=Path.write_text;original_replace=os.replace
        def read_concurrently():
            def read():
                try:observed.append(hosted.record_document(self.state)['state']['meta']['headline'])
                except Exception as error:errors.append(error)
            thread=threading.Thread(target=read);thread.start();thread.join(2)
            self.assertFalse(thread.is_alive())
        def write(path,text,*args,**kwargs):
            if path==target:
                with path.open('w') as stream:
                    read_concurrently()
                    return stream.write(text)
            return original_write(path,text,*args,**kwargs)
        def replace(source,destination,*args,**kwargs):
            if Path(destination)==target:read_concurrently()
            return original_replace(source,destination,*args,**kwargs)
        with mock.patch.object(Path,'write_text',write),mock.patch.object(os,'replace',replace):
            for number in range(3):
                self.document['meta']['headline']=f'Concurrent update {number}';self.write_state()
                read_concurrently()
        self.assertEqual(errors,[])
        self.assertEqual(observed,['Portable delivery','Concurrent update 0','Concurrent update 0',
                                   'Concurrent update 1','Concurrent update 1','Concurrent update 2'])
        target.write_text('{')
        with self.assertRaisesRegex(hosted.PublishError,'source_invalid'):hosted.record_document(self.state)
    def test_full_source_cut_observes_optional_inputs_and_review_artifact_content(self):
        first=hosted.collect(self.inputs)
        self.document['meta']['headline']='State changed';self.write_state()
        state_change=hosted.collect(self.inputs);self.assertNotEqual(first['sourceFingerprint'],state_change['sourceFingerprint'])
        plan=json.loads((ROOT/'tests/fixtures/delivery-views/hosted/valid-plan-review.json').read_text())['plan']['plan']
        (self.state/'plan.json').write_text(json.dumps(plan))
        planned=hosted.collect(self.inputs);self.assertIn('plan',planned['plan'])
        self.assertNotEqual(state_change['sourceFingerprint'],planned['sourceFingerprint'])
        needs={'spec':'delivery-needs-you/1','running':False,'at':'2026-11-15T00:00:00Z','items':[]}
        (self.state/'needs-you.json').write_text(json.dumps(needs))
        needed=hosted.collect(self.inputs);self.assertEqual(needed['needs']['running'],False)
        self.assertNotEqual(planned['sourceFingerprint'],needed['sourceFingerprint'])
        event={'id':1,'at':'2026-11-15T00:00:00Z','kind':'review.recorded','lane':None,'subject':'APP-1',
               'data':{'digest':'a'*64,'candidateRef':'b'*40}}
        (self.state/'journal.jsonl').write_text(json.dumps(event)+'\n')
        missing=hosted.collect(self.inputs)
        folder=self.state/'review-artifacts';folder.mkdir();(folder/('a'*64+'.json')).write_text('unavailable artifact')
        artifact=hosted.collect(self.inputs)
        self.assertNotEqual(missing['sourceFingerprint'],artifact['sourceFingerprint'])
        self.assertEqual(artifact['reviews']['APP-1'],{'unavailable':True})
        # The files view's reads are part of the cut, as the local page embeds them, and a new read is a new cut.
        changes={'spec':'delivery-lane-changes/1','at':'2026-11-15T00:00:00Z','base':'b'*40,'lanes':{},'files':[]}
        (self.state/render.LANE_CHANGES_FILE).write_text(json.dumps(changes))
        filed=hosted.collect(self.inputs)
        self.assertEqual(filed['files'],render.read_lane_changes_block(self.state))
        self.assertEqual(filed['files']['at'],'2026-11-15T00:00:00Z')
        self.assertNotEqual(artifact['sourceFingerprint'],filed['sourceFingerprint'])
        (self.state/render.LANE_CHANGES_FILE).write_text(json.dumps({**changes,'at':'2026-11-15T00:01:00Z'}))
        refiled=hosted.collect(self.inputs)
        self.assertNotEqual(filed['sourceFingerprint'],refiled['sourceFingerprint'])
    def test_the_cut_carries_nothing_of_a_forge_snapshots_checks_on_the_change_request(self):
        # No producer writes an item's checks; one built by hand reaches no cut, and changing it makes no new one.
        self.document['meta']['integration']={'base':'integrate/app','target':'main','remote':'origin'};self.write_state()
        request='https://github.com/acme/app/pull/7'
        (self.state/'journal.jsonl').write_text(json.dumps({'id':1,'at':'2026-11-15T00:00:00Z','kind':'integration.requested',
            'lane':None,'subject':'APP','data':{'changeRequest':request,'head':'a'*40}})+'\n')
        (self.state/'snapshots').mkdir()
        forge=self.state/'snapshots'/'forge.json'
        forge.write_text(json.dumps({'items':[{'changeRequest':request,'checks':{'pending':0,'failing':[{'name':'lint','onTarget':True}]}}]}))
        value=hosted.collect(self.inputs)
        self.assertNotIn('integration',value)
        forge.write_text(json.dumps({'items':[{'changeRequest':request,'checks':{'pending':1,'failing':[]}}]}))
        again=hosted.collect(self.inputs)
        self.assertNotIn('integration',again)
        self.assertEqual(value['sourceFingerprint'],again['sourceFingerprint'])
    def test_changed_cut_symlink_and_different_run_response_are_refused(self):
        original=render.read_needs_block
        def mutate(directory):
            self.document['meta']['headline']='Changed during capture';self.write_state();return original(directory)
        with mock.patch.object(hosted.render,'read_needs_block',side_effect=mutate):
            with self.assertRaises(hosted.public.SourceChanged):hosted.collect(self.inputs)
        # A supervisor pass that rewrites the files view's reads during a cut changes the cut too.
        lane_changes=self.state/render.LANE_CHANGES_FILE
        lane_changes.write_text(json.dumps({'spec':'delivery-lane-changes/1','at':'2026-11-15T00:00:00Z','lanes':{}}))
        read_files=render.read_lane_changes_block
        def rewrite(directory):
            lane_changes.write_text(json.dumps({'spec':'delivery-lane-changes/1','at':'2026-11-15T00:02:00Z','lanes':{}}))
            return read_files(directory)
        with mock.patch.object(hosted.render,'read_lane_changes_block',side_effect=rewrite):
            with self.assertRaises(hosted.public.SourceChanged):hosted.collect(self.inputs)
        (self.state/'plan.json').symlink_to(self.root.parent/'outside')
        with self.assertRaisesRegex(hosted.PublishError,'source_path'):hosted.collect(self.inputs)
    def test_run_children_are_credential_scrubbed_and_all_selected_inputs_rechecked(self):
        self.document['planned'][0]['runId']='run-1';self.write_state()
        self.config['runs']={'argv':[sys.executable,'-c','unused'],'timeoutSeconds':3}
        calls=[]
        view={'spec':'run-view/1','sections':[]}
        def answer(argv,**kwargs):
            calls.append((argv,kwargs))
            return {'runs':[{'runId':'run-1'}]} if 'list' in argv else view
        with mock.patch.object(hosted.views,'run_json',side_effect=answer):value=hosted.collect(self.inputs)
        self.assertEqual(len(calls),4)
        self.assertTrue(all('FIXTURE_PUBLISH_TOKEN' in kwargs['scrub'] for _,kwargs in calls))
        self.assertIn('run-1',value['runs'])
        count=0
        def changing(argv,**kwargs):
            nonlocal count
            count+=1
            return {'runs':[{'runId':'run-1','bytes':count}]} if 'list' in argv else view
        with mock.patch.object(hosted.views,'run_json',side_effect=changing):
            with self.assertRaisesRegex(hosted.PublishError,'source_changed'):hosted.collect(self.inputs)
        version=['before']
        def stable_until_optional(argv,**kwargs):
            return {'runs':[{'runId':'run-1'}]} if 'list' in argv else {**view,'version':version[0]}
        def final_optional(directory):version[0]='after';return None
        with mock.patch.object(hosted.views,'run_json',side_effect=stable_until_optional), \
             mock.patch.object(hosted.render,'read_needs_block',side_effect=final_optional):
            with self.assertRaisesRegex(hosted.PublishError,'source_changed'):hosted.collect(self.inputs)

    def test_run_view_clock_ticks_are_stable_only_in_their_own_fields(self):
        captures=json.loads((ROOT/'tests/fixtures/delivery-views/runs/runs-commands.json').read_text())
        self.config['runs']={'argv':[sys.executable,'-c','unused'],'timeoutSeconds':3}
        def collect(first,second):
            views=iter([first,second])
            def answer(argv,**kwargs):
                return json.loads(captures['runs list --json']) if 'list' in argv else next(views)
            with mock.patch.object(hosted.views,'run_json',side_effect=answer):
                return hosted.collect(self.inputs)
        def work(view):
            return next(section for section in view['sections'] if section['id']=='work')['items']
        for run_id in ('run-ended-plan-then-execute-1','run-open-execute-entered-again-1'):
            self.document['planned'][0]['runId']=run_id
            self.write_state()
            original=json.loads(captures[f'runs view {run_id} --json'])
            later=copy.deepcopy(original)
            later['asOf']='2026-11-20T07:00:03.180Z'
            for item in work(later):
                next(field for field in item['fields'] if field['label']=='Elapsed since start')['value']='3s'
            baseline=collect(original,original)
            self.assertIn(run_id,baseline['runs'])
            self.assertEqual(baseline,collect(original,later))
            self.assertEqual(baseline,collect(later,later))
        self.assertNotEqual(work(later),work(original))
        for change in ('Freshness','Owner','Last observed','State','Elapsed since start','asOf','remove-field',
                       'add-item','remove-item','other-section'):
            modified=copy.deepcopy(later)
            items=work(modified)
            fields=items[0]['fields']
            if change=='remove-field':
                fields.remove(next(field for field in fields if field['label']=='Elapsed since start'))
            elif change=='asOf':
                modified[change]='2026-11-20'
            elif change=='add-item':
                items.append(copy.deepcopy(items[0]))
            elif change=='remove-item':
                items.pop()
            elif change=='other-section':
                for view in (original,modified):
                    view['sections'].append({'id':'other','items':copy.deepcopy(work(view))})
            else:
                next(field for field in fields if field['label']==change)['value']='changed'
            with self.subTest(change=change),self.assertRaisesRegex(hosted.PublishError,'source_changed'):
                collect(original,modified)
        # Neither inventory nor artifact responses are display clocks, even with a matching field name.
        captures=json.loads((ROOT/'tests/fixtures/delivery-views/line-map/parked-round-reports/runs-commands.json').read_text())
        self.document['planned'][0]['runId']='run-7'
        self.write_state()
        for source in ('list','artifact'):
            ticks=iter(['2026-11-20T07:00:01Z','2026-11-20T07:00:02Z'])
            def changing(argv,**kwargs):
                args=argv[argv.index('runs'):]
                result=json.loads(captures[' '.join(args)])
                if args[1]==source and (source=='list' or args[3]=='artifact-round-1'):
                    result['asOf']=next(ticks)
                return result
            with self.subTest(source=source),mock.patch.object(hosted.views,'run_json',side_effect=changing), \
                    self.assertRaisesRegex(hosted.PublishError,'source_changed'):
                hosted.collect(self.inputs)

    def test_a_shared_records_cut_reads_no_seat(self):
        """The hosted page has no seat: collecting a shared record never asks which seat this checkout holds, and its cut
        names none, while the shared list's stamps and wordings go with it."""
        self.document['meta']['collab']={'key':'APP-9','peers':{},'seats':{'s-aaaaaaaaaaaa':{'label':'Ama','admitted':True,'approver':True},
                                                               's-bbbbbbbbbbbb':{'label':'Ben','admitted':True,'approver':True}}}
        self.write_state()
        said={'headline':'Ben marks the draft ready','why':'w','clears':'c','who':'Ben'}
        (self.state/'needs-you.json').write_text(json.dumps({'spec':'delivery-needs-you/1','running':False,'at':'2026-11-15T00:00:00Z',
            'summaryAll':'1 thing needs Ben.','items':[{'holding':False,'source':'acceptance','text':'t','clears':'c','kind':'drafts',
            'who':'operator','scope':'queue','seat':'s-bbbbbbbbbbbb','said':said,'saidAll':said,'saidRole':said}]}))
        with mock.patch.object(hosted.render.review_state,'local_seat',return_value='s-bbbbbbbbbbbb') as local:
            cut=hosted.collect(self.inputs)
        local.assert_not_called()
        self.assertNotIn('viewer',cut)
        self.assertEqual(cut['needs']['summaryAll'],'1 thing needs Ben.')
        self.assertEqual((cut['needs']['items'][0]['scope'],cut['needs']['items'][0]['seat']),('queue','s-bbbbbbbbbbbb'))

    def prepare_watch(self):
        (self.root/'.git').mkdir();(self.root/'views.json').write_text(json.dumps(CFG))
        (self.root/'binding.json').write_text(json.dumps({'state':{'directory':'state','publishers':[{'argv':['must-not-run']}]}}))
        gen=self.root/'generation';gen.mkdir()
        return SimpleNamespace(config='views.json',binding='binding.json',state_dir=str(self.state),key='APP-1',generation=str(gen),resume=False)

    def test_automatic_observer_publishes_state_plan_needs_and_artifact_without_tracker(self):
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];stage=[0];published=[]
        event={'id':1,'at':'2026-11-15T00:00:00Z','kind':'review.recorded','lane':None,'subject':'APP-1',
               'data':{'digest':'a'*64,'candidateRef':'b'*40}}
        (self.state/'journal.jsonl').write_text(json.dumps(event)+'\n')
        plan=json.loads((ROOT/'tests/fixtures/delivery-views/hosted/valid-plan-review.json').read_text())['plan']['plan']
        def sleep(seconds):
            clock[0]+=seconds
            snapshots=[call for call in api.calls if call[1]=='snapshots']
            if len(snapshots)>stage[0]:
                published.append(json.loads(snapshots[-1][2])['sourceFingerprint']);stage[0]+=1
                if stage[0]==1:self.document['meta']['headline']='Automatic state';self.write_state()
                elif stage[0]==2:(self.state/'plan.json').write_text(json.dumps(plan))
                elif stage[0]==3:(self.state/'needs-you.json').write_text(json.dumps({'spec':'delivery-needs-you/1','running':False,'at':'2026-11-15T00:00:00Z','items':[]}))
                elif stage[0]==4:
                    (self.state/'review-artifacts').mkdir();(self.state/'review-artifacts'/('a'*64+'.json')).write_text('new artifact only')
                else:(self.state/'state.json').unlink()
            if clock[0]>30:self.fail('observer did not publish each source change')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertEqual(len(published),5);self.assertEqual(len(set(published)),5)
        self.assertTrue(all(call[1] in ('status','session','snapshots','confirm') for call in api.calls))

    def test_continuous_changes_publish_within_maximum_deferral(self):
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];published=[]
        def collect(a,i):published.append(clock[0]);return hosted.collect(i)
        def sleep(seconds):
            clock[0]+=seconds;self.document['meta']['headline']=f'Change {clock[0]}';self.write_state()
            if len(published)==2:(self.state/'state.json').unlink()
            if clock[0]>25:self.fail('continuous changes starved publication')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=collect), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertLessEqual(published[0],10.25);self.assertLessEqual(published[1]-published[0],10.25)

    def idle_reads(self):
        """What each idle pass of the watcher opens of the record: its main loop's reads and one check of its monitor
        thread, counted by file, over twenty seconds after its first cut, in which nothing changes."""
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];passes=[];opened=[];window=[];first=[None];mark=[0,0]
        self.journal('review.recorded',{'digest':'a'*64,'candidateRef':'b'*40})
        main=threading.current_thread();real_os=os.open;real_io=io.open;real_monitor=hosted.monitor_liveness
        def counted(real):
            def opening(path,*args,**kwargs):
                if threading.current_thread() is main and isinstance(path,(str,os.PathLike)) and Path(path).name in ('state.json','journal.jsonl'):
                    opened.append(Path(path).name)
                return real(path,*args,**kwargs)
            return opening
        def monitor(alive,stop):
            window.append(alive);return real_monitor(alive,stop)
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None and any(call[1]=='snapshots' for call in api.calls):first[0]=clock[0];mark[:]=[len(opened),len(api.calls)]
            elif first[0] is not None and clock[0]<=first[0]+20:
                window[0]()
                if len(api.calls)==mark[1]:passes.append(collections.Counter(opened[mark[0]:]))
                mark[:]=[len(opened),len(api.calls)]
            elif first[0] is not None:(self.state/'state.json').unlink()
            if clock[0]>60:self.fail('the watcher never published')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted,'monitor_liveness',side_effect=monitor), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(os,'open',side_effect=counted(real_os)),mock.patch.object(io,'open',side_effect=counted(real_io)), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertGreaterEqual(len(passes),60)
        return passes

    def test_an_idle_pass_reads_neither_the_state_nor_the_journal(self):
        """An idle pass compares the record's keys and reads neither file, in its main loop or its monitor's check. At
        the base each opened the state and the journal three times: the final-cut request's record check and
        `selected_files` in the main loop, and the monitor's check."""
        self.assertEqual({tuple(sorted(counts.items())) for counts in self.idle_reads()},{()})

    def reaction(self,change,reacted=None):
        """Seconds of the watcher's clock from `change(c)`, made on an idle pass five seconds after its first cut, to the
        sleep after the first pass after which `reacted(api)` holds, or to the watcher's end when `reacted` is None: 0
        is an end on the very next pass. Each test's number is the base's, measured with this harness on it."""
        if not hasattr(self,'arguments'):self.arguments=self.prepare_watch()
        arguments=self.arguments;api=FakeAPI();clock=[0.0];first=[None];changed=[None];seen=[None];inputs=[self.inputs]
        (self.state/'journal.jsonl').write_text('');self.journal('review.recorded',{'digest':'a'*64,'candidateRef':'b'*40})
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None:
                if any(call[1]=='snapshots' for call in api.calls):first[0]=clock[0]
            elif changed[0] is None:
                if clock[0]>=first[0]+5:
                    changed[0]=clock[0];change(SimpleNamespace(arguments=arguments,api=api,inputs=inputs,calls=len(api.calls),
                                                               stop=lambda:handlers.call_args_list[0].args[1](signal.SIGTERM,None)))
            elif reacted is not None and seen[0] is None and reacted(api):
                seen[0]=clock[0];(self.state/'state.json').unlink()
            if clock[0]>60:self.fail('the watcher never saw the change')
        with mock.patch.object(hosted,'load_inputs',side_effect=lambda a:inputs[0]),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal') as handlers,mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertIsNotNone(changed[0],'the watcher ended before the change')
        return round((clock[0] if reacted is None else seen[0])-changed[0],6)

    def published_since(self,change):
        return lambda api:any(call[1]=='snapshots' for call in api.calls[change.calls:])

    def test_a_new_entry_reaches_the_watcher_as_fast_as_before(self):
        marks=[]
        def change(c):marks.append(c);self.journal('review.started',{'round':1,'head':'b'*40,'lenses':['lens.outcome-correctness'],'restart':False})
        self.assertEqual(self.reaction(change,lambda api:self.published_since(marks[0])(api)),hosted.DEBOUNCE+.25)

    def test_a_review_artifact_reaches_the_watcher_as_fast_as_before(self):
        marks=[]
        def change(c):
            marks.append(c);(self.state/'review-artifacts').mkdir();(self.state/'review-artifacts'/('a'*64+'.json')).write_text('artifact')
        self.assertEqual(self.reaction(change,lambda api:self.published_since(marks[0])(api)),hosted.DEBOUNCE+.25)

    def test_a_stop_reaches_the_watcher_as_fast_as_before(self):
        self.assertEqual(self.reaction(lambda c:c.stop()),0)
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['state'],'stopped')

    def test_a_retry_reaches_the_watcher_as_fast_as_before(self):
        marks=[]
        def change(c):marks.append(c);hosted.atomic(self.state/hosted.RETRY,{'nonce':'c'*64,'resume':False})
        self.assertEqual(self.reaction(change,lambda api:len(api.calls)>marks[0].calls),.25)

    def test_a_removed_record_reaches_the_watcher_as_fast_as_before(self):
        """Within one pass, as finish line 1 accepts: the watcher ends on the very pass after the removal, as at the base."""
        self.assertEqual(self.reaction(lambda c:(self.state/'journal.jsonl').unlink()),0)

    def test_a_removed_generation_reaches_the_watcher_as_fast_as_before(self):
        self.assertEqual(self.reaction(lambda c:Path(c.arguments.generation).rmdir()),0)

    def test_a_changed_config_reaches_the_watcher_as_fast_as_before(self):
        def change(c):
            config=copy.deepcopy(self.inputs.config);config['hosted']['repositoryId']='repo_B'
            c.inputs[0]=SimpleNamespace(**{**vars(self.inputs),'config':config})
        said=lambda api:(hosted.read_json(self.state/hosted.STATUS,optional=True) or {}).get('code')=='configuration_changed'
        self.assertEqual(self.reaction(change,said),.25)

    def test_a_close_reaches_the_watcher_as_fast_as_before(self):
        at=int(time.time()*1000);taken=[]
        def change(c):
            hosted.atomic(self.state/hosted.TERMINAL,{'spec':'hosted-terminal/1','entry':1,'source':'.','recordDigest':'d'*64,'requestedAt':at,
                                                      'retryUntil':at+hosted.FINAL_RETRY_SECONDS*1000,'state':'capture-pending','digest':None,'sourceFingerprint':None})
        def final(*args,**kwargs):taken.append(True);return {'state':'final-published'}
        with mock.patch.object(hosted,'terminal_step',side_effect=final):
            self.assertEqual(self.reaction(change),0)
        self.assertEqual(taken,[True])

    def test_a_canonical_file_swapped_for_a_link_to_its_own_bytes_is_refused_on_the_next_pass(self):
        """The link and containment checks read nothing, so they run on every pass, idle or not: a canonical file
        swapped for a link to a copy of its own bytes, which changes nothing a parse would see, is refused at once, by
        the same code as at the base."""
        (self.state/'plan.json').write_text(json.dumps(json.loads((ROOT/'tests/fixtures/delivery-views/hosted/valid-plan-review.json').read_text())['plan']['plan']))
        for name,code in (('plan.json','source_path'),('needs-you.json','source_path'),('state.json','sidecar_unsafe'),('journal.jsonl','sidecar_unsafe')):
            with self.subTest(name):
                if name=='needs-you.json':(self.state/name).write_text(json.dumps({'spec':'delivery-needs-you/1','running':False,'at':'2026-11-15T00:00:00Z','items':[]}))
                said=[]
                def change(c,name=name):
                    copied=self.state/('.copy-'+name);copied.write_bytes((self.state/name).read_bytes())
                    link=self.state/('.link-'+name);link.symlink_to(copied.name);os.replace(link,self.state/name)
                def refused(api):
                    status=hosted.read_json(self.state/hosted.STATUS,optional=True) or {}
                    if status.get('state')=='failed':said.append(status['code']);return True
                self.assertEqual(self.reaction(change,refused),.25)
                self.assertEqual(said,[code])
                for path in [self.state/name,*self.state.glob('.copy-*')]:path.unlink(missing_ok=True)
                self.document=render.review_state.initial_state('Portable delivery')
                self.document['planned']=[{'subject':'APP-1','title':'Work','lane':None,'stage':'building'}]
                self.write_state();(self.state/'journal.jsonl').write_text('');(self.state/hosted.STATUS).unlink()
                for leftover in self.state.glob('hosted-*'):leftover.unlink()

    def test_an_idle_minute_publishes_only_confirmations(self):
        """With nothing changed, the minute after the first cut sends a confirmation every CONFIRM_SECONDS and nothing
        else: no snapshot."""
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];first=[None]
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None and any(call[1]=='snapshots' for call in api.calls):first[0]=(clock[0],len(api.calls))
            elif first[0] is not None and clock[0]>first[0][0]+61:(self.state/'state.json').unlink()
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertEqual([call[1] for call in api.calls[first[0][1]:]],['status','confirm']*2)

    def test_an_idle_confirmation_reads_neither_record_file_and_a_record_write_is_collected_in_full_at_the_next(self):
        """Over an unchanged record a confirmation reuses the last cut's record-derived parts, opening neither the state
        nor the journal and collecting nothing, and still carries a lane's run file that moved since: the very cut a
        collection then gives. A record written again, here with the same bytes, which changes nothing a parse sees, is
        collected in full, as at the base, and the confirmation after it collects nothing again."""
        file=json.loads((ROOT/'tests/delivery_views_page/lane-run-file.json').read_text());(self.state/'lane-runs').mkdir()
        move=lambda done:hosted.atomic(self.state/'lane-runs'/'APP-1.json',{**file,'total':500,'done':done})
        self.journal('lane.run.started',{'run':file['run'],'kind':'check','head':file['head'],'total':5},lane='lane-1');move(1)
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];first=[None];opened=[];collected=[];done=set();probe=[];probing=[False]
        main=threading.current_thread();real_os=os.open;real_io=io.open
        def counted(real):
            def opening(path,*args,**kwargs):
                if (threading.current_thread() is main and not probing[0] and isinstance(path,(str,os.PathLike))
                        and Path(path).name in ('state.json','journal.jsonl')):
                    opened.append((clock[0],Path(path).name))
                return real(path,*args,**kwargs)
            return opening
        def collect(a,i):collected.append(clock[0]);return hosted.collect(i)
        def collection():
            # The test's own collection, to compare: its reads aren't the watcher's.
            probing[0]=True;probe.append(hosted.collect(self.inputs));probing[0]=False
        def at(when):
            due=first[0] is not None and clock[0]>=first[0]+when and when not in done
            if due:done.add(when)
            return due
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None and any(call[1]=='snapshots' for call in api.calls):first[0]=clock[0]
            if at(15):move(2)
            if at(31):collection()
            if at(45):
                same=self.state/'.same-state.json';same.write_bytes((self.state/'state.json').read_bytes());os.replace(same,self.state/'state.json')
            if at(80):(self.state/'state.json').unlink()
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=collect), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(os,'open',side_effect=counted(real_os)),mock.patch.object(io,'open',side_effect=counted(real_io)), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        start=first[0];after=[call for call in api.calls if call[1]!='status'][2:]
        # The confirmation at 30 seconds sends the remade cut, the write at 45 is collected after its debounce, and the
        # confirmation at 60 sends the cut it holds.
        self.assertEqual([call[1] for call in after],['snapshots','snapshots','confirm'],[call[1] for call in after])
        remade=json.loads(after[0][2])
        self.assertEqual(remade['laneRuns']['APP-1']['done'],2)
        self.assertEqual(hosted.public.encode(remade),hosted.public.encode(probe[0]))
        self.assertEqual([round(when-start,2) for when in collected if start<when<start+80],[hosted.DEBOUNCE+45],collected)
        self.assertEqual([name for when,name in opened if start<when<start+45],[])
        self.assertIn('state.json',[name for when,name in opened if start+45<=when<start+60])
        self.assertEqual([name for when,name in opened if start+60<=when<start+80],[])

    def confirmations(self,changes,*patches):
        """Run the watcher for 80 seconds after its first cut, calling each of `changes`, by its second after that cut,
        on the first pass at or past it, under `patches`. What it sent after the first cut, but status calls, when it
        collected, by seconds after the cut, and the first cut's bytes."""
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];first=[None];collected=[];done=set()
        def collect(a,i):collected.append(clock[0]);return hosted.collect(i)
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None and any(call[1]=='snapshots' for call in api.calls):first[0]=(clock[0],len(api.calls))
            for when,change in changes.items():
                if first[0] is not None and clock[0]>=first[0][0]+when and when not in done:done.add(when);change()
            if first[0] is not None and clock[0]>=first[0][0]+80:(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>200:self.fail(f'the watcher never ended: {hosted.read_json(self.state/hosted.STATUS,optional=True)}')
        with contextlib.ExitStack() as stack:
            for patch in patches:stack.enter_context(patch)
            with mock.patch.object(hosted,'load_inputs',side_effect=lambda a:self.inputs),mock.patch.object(hosted,'Transport'), \
                 mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=collect), \
                 mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
                 mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
                hosted.watch(arguments,self.inputs)
        start,mark=first[0]
        return ([(call[1],json.loads(call[2]) if call[1]=='snapshots' else None) for call in api.calls[mark:] if call[1]!='status'],
                [round(when-start,2) for when in collected if start<when<start+80],
                next(call[2] for call in reversed(api.calls[:mark]) if call[1]=='snapshots'))

    def test_a_runs_view_that_moved_without_a_record_write_is_collected_in_full_at_the_next_confirmation(self):
        """The runs view moves without a record write. A confirmation reads it, and one that moved is collected in
        full: the held cut isn't sent again."""
        moved=[0];config=copy.deepcopy(self.inputs.config);config['runs']={'argv':['runs-command'],'timeoutSeconds':10}
        self.inputs=SimpleNamespace(**{**vars(self.inputs),'config':config})
        def runs(doc,config,argv,run):run('runs','list','--json');return {}
        real=hosted.views.run_json
        answer=lambda argv,**kwargs:{'spec':'run-list/1','runs':[],'moved':moved[0]} if argv[-3:]==['runs','list','--json'] else real(argv,**kwargs)
        sent,collected,_=self.confirmations({15:lambda:moved.__setitem__(0,1)},
            mock.patch.object(hosted,'read_runs',side_effect=runs),mock.patch.object(hosted.views,'run_json',side_effect=answer))
        self.assertEqual([name for name,_ in sent],['snapshots','confirm'])
        # Collected once, by the confirmation thirty seconds after the cut.
        self.assertEqual(len(collected),1);self.assertTrue(29<=collected[0]<=30,collected)

    def test_a_configuration_that_changed_without_a_record_write_is_collected_in_full_at_the_next_confirmation(self):
        """A configuration read again with another title, the record unchanged, is collected in full at the next
        confirmation, whose cut carries the new title."""
        def change():
            config=copy.deepcopy(self.inputs.config);config['title']='Renamed';self.inputs=SimpleNamespace(**{**vars(self.inputs),'config':config})
        sent,collected,_=self.confirmations({15:change})
        self.assertEqual([name for name,_ in sent],['snapshots','confirm'])
        # Collected once, by the confirmation thirty seconds after the cut.
        self.assertEqual(len(collected),1);self.assertTrue(29<=collected[0]<=30,collected)
        self.assertEqual(sent[0][1]['view']['title'],'Renamed')

    def test_a_binding_that_changed_without_a_record_write_is_collected_in_full_at_the_next_confirmation(self):
        """A binding read again with another publisher, the configuration and the record unchanged, is collected in full
        at the next confirmation."""
        def change():
            binding={**self.inputs.binding,'state':{**self.inputs.binding['state'],'publishers':[{'argv':['another']}]}}
            self.inputs=SimpleNamespace(**{**vars(self.inputs),'binding':binding})
        sent,collected,_=self.confirmations({15:change})
        # Collected once, by the confirmation thirty seconds after the cut, and confirmed: the cut is the same.
        self.assertEqual([name for name,_ in sent],['confirm','confirm'])
        self.assertEqual(len(collected),1);self.assertTrue(29<=collected[0]<=30,collected)

    def test_a_record_replaced_with_the_same_size_and_time_just_before_a_confirmation_is_collected_in_full_at_it(self):
        """A state replaced, its size and modification time kept and only its inode new, within the debounce of the
        next confirmation, is collected in full at that confirmation rather than confirmed from the held cut."""
        def replace():
            path=self.state/'state.json';seen=path.stat();copied=self.state/'.same.json'
            copied.write_bytes(path.read_bytes());os.utime(copied,ns=(seen.st_atime_ns,seen.st_mtime_ns));os.replace(copied,path)
        sent,collected,_=self.confirmations({29.5:replace})
        # Collected by the confirmation, before the main loop's debounce would have.
        self.assertTrue(collected and collected[0]<29.5+hosted.DEBOUNCE,collected)

    def test_a_status_override_that_expires_while_the_record_is_idle_is_collected_in_full_at_the_next_confirmation(self):
        """The record's status line is worked out against the clock: an override that expires while nothing is written
        is collected in full at the next confirmation, whose cut carries the derived line, as at the base."""
        import datetime
        start=datetime.datetime(2026,11,15,tzinfo=datetime.timezone.utc)
        at=lambda seconds:(start+datetime.timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
        self.document['meta']['statusOverride']={'text':'Held for the lead','setAt':at(0),'expiresAt':at(45)}
        self.write_state()
        sent,collected,cut=self.confirmations({},mock.patch.object(hosted.render.review_state,'now',side_effect=lambda:at(hosted.time.monotonic())))
        self.assertEqual(json.loads(cut)['document']['status']['source'],'override')
        self.assertEqual([name for name,_ in sent],['confirm','snapshots'])
        self.assertEqual(sent[1][1]['document']['status']['source'],'derived')
        self.assertEqual(len(collected),1);self.assertTrue(45<=collected[0]<=60,collected)

    def test_an_idle_minute_validates_its_cut_once(self):
        """The same bytes validate as they did: an idle minute's confirmations, over the cut the first collection
        validated, validate nothing again."""
        real=hosted.public.validate;validated=[]
        def validate(value,**kwargs):validated.append(hosted.public.encode(value));return real(value,**kwargs)
        sent,collected,cut=self.confirmations({},mock.patch.object(hosted.public,'validate',side_effect=validate))
        self.assertEqual(([name for name,_ in sent],collected),(['confirm']*2,[]))
        self.assertEqual(validated.count(cut),1)

    def test_an_idle_minutes_confirmations_neither_parse_nor_encode_the_held_cut(self):
        """A confirmation over the record its watcher holds sends the cut it holds, as an object and as bytes: the held
        cut is encoded once, at the pass that first cut it, and never parsed or encoded at a confirmation."""
        real_encode=hosted.public.encode;real_loads=hosted.json.loads;encoded=[];parsed=[]
        def encode(value):
            data=real_encode(value)
            if isinstance(value,dict) and 'sourceFingerprint' in value:encoded.append((hosted.time.monotonic(),data))
            return data
        def loads(text,*args,**kwargs):
            parsed.append((hosted.time.monotonic(),text));return real_loads(text,*args,**kwargs)
        sent,collected,cut=self.confirmations({},mock.patch.object(hosted.public,'encode',side_effect=encode),
                                              mock.patch.object(hosted.json,'loads',side_effect=loads))
        self.assertEqual(([name for name,_ in sent],collected),(['confirm']*2,[]))
        first={when for when,data in encoded if data==cut};self.assertEqual(len(first),1)
        # Only the pass that first cut it parses it, as the viewer receives it.
        self.assertEqual({when for when,text in parsed if (text.encode() if isinstance(text,str) else bytes(text))==cut}-first,set())

    def test_a_held_cut_dropped_by_a_failed_confirmation_read_leaves_the_publisher_holding_no_bytes(self):
        """A confirmation whose reads fail drops the held cut and is collected in full; the publisher lets go of the
        held bytes with it, so a watcher keeps no copy of a cut it no longer holds."""
        publishers=[];real=hosted.moving_reads;clock=lambda:hosted.time.monotonic()
        class Recording(hosted.Publisher):
            def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);publishers.append(self)
        started=[]
        def failing(*args,**kwargs):
            if not started:started.append(clock())
            if clock()-started[0]>=15:raise OSError('unreadable')
            return real(*args,**kwargs)
        sent,collected,_=self.confirmations({},mock.patch.object(hosted,'Publisher',Recording),
                                            mock.patch.object(hosted,'moving_reads',side_effect=failing))
        self.assertEqual([name for name,_ in sent],['confirm']*2)
        self.assertEqual(len(collected),2)
        self.assertTrue(publishers);self.assertEqual([publisher.encoded for publisher in publishers],[None]*len(publishers))

    def machine(self):
        """A machine ledger of this test's own, its pressure fixed, holding a claim of this delivery in this repository and
        one of another's."""
        folder=self.root/'machine';self.enterContext(mock.patch.dict(os.environ,{'AGENT_SKILLS_MACHINE_DIR':str(folder)}))
        views=hosted.render.state_views()
        self.enterContext(mock.patch.object(views,'machine_reading',return_value={'cores':10,'load5':1.0,'swapUsedBytes':None}))
        ledger=views._machine_module().Ledger(folder);ledger.set_capacity(10,'a test')
        (self.root/'.git').mkdir(exist_ok=True);repository=str((self.root/'.git').resolve())
        for claim in (ledger.request('run','ours',slots=2,repository=repository,delivery='Portable delivery'),
                      ledger.request('run','theirs',slots=3,repository='/elsewhere/.git',delivery='OTHER-1')):
            self.addCleanup(claim.release)

    def test_a_machine_block_given_no_owners_is_todays_and_given_the_records_owners_reads_no_state(self):
        """`read_machine_block` given no owners reads each record's state for them, as it always has; given the
        `claimants_of` of the state a caller holds, it gives the same block without opening the state."""
        self.machine();opened=[];real=hosted.render._bounded_text
        def bounded(path,*args):opened.append(Path(path).name);return real(path,*args)
        today=hosted.render.read_machine_block(self.state)
        with mock.patch.object(hosted.render,'_bounded_text',side_effect=bounded):
            given=hosted.render.read_machine_block(self.state,owners=[hosted.render.claimants_of(self.state,self.document)])
            self.assertNotIn('state.json',opened)
            default=hosted.render.read_machine_block(self.state)
            self.assertIn('state.json',opened)
        for block in (today,given,default):block['readAt']=None
        self.assertEqual(given,today);self.assertEqual(default,today)
        self.assertEqual([claim.get('ours') for claim in today['running']],[True,None])

    def test_an_idle_confirmation_with_the_machine_busy_reads_neither_record_file(self):
        """With claims on the machine, a confirmation reads the machine and names this delivery's own claims from the
        record it holds: it opens neither the state nor the journal, and sends what a collection would."""
        arguments=self.prepare_watch();self.machine();api=FakeAPI();clock=[0.0];first=[None];opened=[];probe=[];probing=[False]
        main=threading.current_thread();real_os=os.open;real_io=io.open
        def counted(real):
            def opening(path,*args,**kwargs):
                if (threading.current_thread() is main and not probing[0] and isinstance(path,(str,os.PathLike))
                        and Path(path).name in ('state.json','journal.jsonl') and first[0] is not None):
                    opened.append((clock[0],Path(path).name))
                return real(path,*args,**kwargs)
            return opening
        def sleep(seconds):
            clock[0]+=seconds
            if first[0] is None and any(call[1]=='snapshots' for call in api.calls):first[0]=(clock[0],len(api.calls))
            if first[0] is not None and clock[0]>=first[0][0]+31 and not probe:
                probing[0]=True;probe.append(hosted.collect(self.inputs));probing[0]=False
            if first[0] is not None and clock[0]>=first[0][0]+65:(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>200:self.fail('the watcher never ended')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(os,'open',side_effect=counted(real_os)),mock.patch.object(io,'open',side_effect=counted(real_io)), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        start,mark=first[0]
        self.assertEqual([call[1] for call in api.calls[mark:] if call[1]!='status'],['confirm']*2)
        self.assertEqual([name for when,name in opened if when<start+65],[])
        first_cut=json.loads(next(call[2] for call in reversed(api.calls[:mark]) if call[1]=='snapshots'))
        self.assertEqual(first_cut['machine']['running'],probe[0]['machine']['running'])
        self.assertEqual([claim.get('ours') for claim in first_cut['machine']['running']],[True,None])

    def test_a_closed_records_moving_reads_carry_no_machine_as_its_cut_carries_none(self):
        """A closed delivery's cut carries no machine, so what a confirmation reads of it carries none either, while an
        open or reopened one's carries the machine's public row."""
        machine={'name':'m','capacity':10,'used':2,'running':[{'label':'x','delivery':'D','story':'S','repository':'r','slots':2,'exclusive':False,
                 'enqueuedAt':None,'startedAt':None,'expectedEnd':None,'usualSeconds':None}],'waiting':[],'overrides':[],'load':1,'cores':10,
                 'swapUsedBytes':None,'limits':None,'readAt':'2026-11-15T00:00:00Z'}
        document={'state':self.document,'journal':[{'id':1,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','lane':None,'subject':None,'data':{}}]}
        with mock.patch.object(hosted.render,'read_machine_block',return_value=machine):
            self.assertIsNone(hosted.moving_reads(self.state,self.inputs,document)['machine'])
            self.assertEqual(hosted.moving_reads(self.state,self.inputs,{**document,'journal':[]})['machine']['running'],[{'slots':2}])
            # Work after the close reopens it, as the page reads it, and its cut carries the machine again.
            reopened={**document,'journal':[*document['journal'],{'id':2,'kind':'lane.assigned','at':'2026-11-15T00:00:01Z','lane':'lane-1','subject':'APP-1','data':{}}]}
            self.assertEqual(hosted.moving_reads(self.state,self.inputs,reopened)['machine']['running'],[{'slots':2}])

    def watched(self,arguments,api,step,collect=None):
        """Run the watcher against `api` until it exits, calling `step(published)` with each new cut it publishes."""
        clock=[0.0];seen=[0]
        def sleep(seconds):
            clock[0]+=seconds
            snapshots=[json.loads(call[2]) for call in api.calls if call[1]=='snapshots']
            if len(snapshots)>seen[0]:seen[0]=len(snapshots);step(snapshots[-1])
            else:step(None)
            if clock[0]>60:self.fail(f'the watcher stopped publishing after {seen[0]} cuts: {hosted.status(self.state,self.config["hosted"],"APP-1")}')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=collect or (lambda a,i:hosted.collect(i))), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)

    def test_a_run_s_file_alone_publishes_within_sixty_seconds_and_at_most_once_in_thirty_and_an_entry_at_once(self):
        file=json.loads((ROOT/'tests/delivery_views_page/lane-run-file.json').read_text());(self.state/'lane-runs').mkdir()
        def move(done):hosted.atomic(self.state/'lane-runs'/'APP-1.json',{**file,'total':500,'done':done})
        self.journal('lane.run.started',{'run':file['run'],'kind':'check','head':file['head'],'total':5},lane='lane-1');move(1)
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];cuts=[];moved=[0]
        # subprocess waits for a slow child by this same sleep, so a busy machine puts the clock between quarter seconds.
        done=set()
        def at(when):
            due=clock[0]>=when and when not in done
            if due:done.add(when)
            return due
        def sleep(seconds):
            clock[0]+=seconds
            snapshots=[json.loads(call[2]) for call in api.calls if call[1]=='snapshots']
            if len(snapshots)>len(cuts):cuts.append((clock[0],snapshots[-1]))
            # The file moves every second, and nothing else does until the entry at 130 seconds.
            if clock[0]<150 and int(clock[0])>moved[0]:moved[0]=int(clock[0]);move(moved[0])
            if at(130):self.journal('review.started',{'round':1,'head':file['head'],'lenses':['lens.outcome-correctness'],'restart':False},lane='lane-1')
            if clock[0]>150:(self.state/'state.json').unlink()
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        times=[at for at,_ in cuts];alone=[at for at in times if at<=130]
        gaps=[round(later-earlier,6) for earlier,later in zip(alone,alone[1:])]
        self.assertGreaterEqual(len(gaps),3);self.assertTrue(all(30<=gap<=60 for gap in gaps),times)
        self.assertTrue(any(130<at<=135 for at in times),times)
        self.assertEqual(len({value['sourceFingerprint'] for _,value in cuts}),len(cuts))
        self.assertTrue(all(value['laneRuns']['APP-1']['total']==500 for _,value in cuts))

    def test_the_machine_alone_publishes_within_sixty_seconds_and_at_most_once_in_thirty_and_an_entry_at_once(self):
        folder=self.root/'machine';self.enterContext(mock.patch.dict(os.environ,{'AGENT_SKILLS_MACHINE_DIR':str(folder)}))
        views=hosted.render.state_views();load=[1.0]
        self.enterContext(mock.patch.object(views,'machine_reading',side_effect=lambda probe:{'cores':10,'load5':load[0],'swapUsedBytes':None}))
        ledger=views._machine_module().Ledger(folder);ledger.set_capacity(10,'a test')
        arguments=self.prepare_watch();api=FakeAPI();clock=[0.0];cuts=[];held=[];moved=[0]
        self.addCleanup(lambda:[claim.release() for claim in held])
        # subprocess waits for a slow child by this same sleep, so a busy machine puts the clock between quarter seconds.
        done=set()
        def at(when):
            due=clock[0]>=when and when not in done
            if due:done.add(when)
            return due
        def sleep(seconds):
            clock[0]+=seconds
            snapshots=[json.loads(call[2]) for call in api.calls if call[1]=='snapshots']
            if len(snapshots)>len(cuts):cuts.append((clock[0],snapshots[-1]))
            # Claims come and go every second to 100 seconds, an entry lands at 100.25 and a reading that says the same after it.
            if clock[0]<100 and int(clock[0])>moved[0]:
                moved[0]=int(clock[0])
                if held:held.pop().release()
                held.append(ledger.request('run','x',label='x',slots=1+moved[0]%9))
            if at(100.25):self.journal('review.started',{'round':1,'head':'b'*40,'lenses':['lens.outcome-correctness'],'restart':False},lane='lane-1')
            if clock[0]>110:load[0]=1.3
            if clock[0]>220:(self.state/'state.json').unlink()
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        times=[at for at,_ in cuts];alone=[at for at in times if at<=100]
        gaps=[round(later-earlier,6) for earlier,later in zip(alone,alone[1:])]
        self.assertGreaterEqual(len(gaps),2);self.assertTrue(all(30<=gap<=60 for gap in gaps),times)
        self.assertTrue(any(100<at<=105 for at in times),times)
        prints=[value['sourceFingerprint'] for _,value in cuts];self.assertTrue(all(one!=other for one,other in zip(prints,prints[1:])))
        self.assertTrue(all('machine' in value for _,value in cuts[1:]))
        # Nothing moved after the entry's cut, so the watcher only confirmed it, however often it read the machine.
        self.assertEqual([at for at in times if at>105],[],times)

    def test_the_hub_publishes_a_machine_change_at_the_same_pace_and_a_wobbling_load_never_and_no_foreign_claim_s_words(self):
        """Through run-delivery's own `hub_cut`, whose fingerprint holds the lines it draws."""
        path=ROOT/'skills/run-delivery/scripts/run_delivery.py'
        spec=importlib.util.spec_from_file_location('run_delivery_hub_cut',path);flow=importlib.util.module_from_spec(spec);spec.loader.exec_module(flow)
        subprocess.run(['git','init','-q',str(self.root)],check=True);quieten(self.root);own=str((self.root/'.git').resolve())
        self.document['meta'].update(headline='Ours',trackerParent='PH-1');self.write_state()
        hub=self.root/'hub';hub.mkdir()
        line={'row':1,'key':'PH-1','title':'Epic 1','plan':'docs/plans/p/epic-1.md','scope':'','dependsOn':[],'cutFrom':None,'member':True,
              'found':{'source':'record','path':str(self.state)},'planFile':True,'reviewAligned':True,'state':'Building','marks':[],
              'stops':[0,1],'release':None,'from':None,'dashed':False}
        doc={'updated':'2026-12-03T12:00:00Z','warnings':[],'lines':[line],'program':{'name':'Hub','folder':'p','default':'main',
             'state':'Underway','headline':'Line 1 is running: 0 of 1 stops.','note':None}}
        hosted.atomic(hub/'program.json',doc)
        folder=self.root/'planted-machine';self.enterContext(mock.patch.dict(os.environ,{'AGENT_SKILLS_MACHINE_DIR':str(folder)}))
        c=SimpleNamespace(release=ROOT);flow.plan_validator(c)
        import render as hub_render
        views=hub_render.state_views();load=[26.1]
        self.enterContext(mock.patch.object(views,'_machine_name',return_value='planted-host'))
        self.enterContext(mock.patch.object(views,'machine_reading',side_effect=lambda probe:{'cores':10,'load5':load[0],'swapUsedBytes':None}))
        ledger=views._machine_module().Ledger(folder);ledger.set_capacity(10,'planted-capacity')
        foreign={'repository':'/planted/planted-repository/.git','delivery':'PLANTED-1','story':'PLANTED-2'}
        self.addCleanup(ledger.request('run','planted',label='planted-label',slots=3,now_why='planted-reason',**foreign).release)
        self.addCleanup(ledger.request('run','planted',label='planted-own',slots=2,repository=own,delivery='Ours',story='APP-1').release)
        arguments=self.prepare_hub(hub);api=FakeAPI();clock=[0.0];cuts=[];held=[];passes=[]
        self.addCleanup(lambda:[claim.release() for claim in held])
        def collect(a,i):passes.append(clock[0]);return flow.hub_cut(c,'docs/plans/p/plan.md')
        # subprocess waits for a slow child by this same sleep, so a busy machine puts the clock between quarter seconds.
        done=set()
        def at(when):
            due=clock[0]>=when and when not in done
            if due:done.add(when)
            return due
        def sleep(seconds):
            clock[0]+=seconds
            snapshots=[json.loads(call[2]) for call in api.calls if call[1]=='snapshots']
            if len(snapshots)>len(cuts):cuts.append((clock[0],snapshots[-1]))
            load[0]=26.1 if load[0]==26.4 else 26.4
            if at(100.25):held.append(ledger.request('run','planted',label='planted-late',slots=4,**foreign))
            if at(200.25):self.journal('review.started',{'round':1,'head':'b'*40,'lenses':['lens.outcome-correctness'],'restart':False},lane='lane-1');self.document['planned'][0]['stage']='review';self.document['planned'].append({'subject':'APP-2','title':'More','lane':None,'stage':'building'});self.write_state()
            if clock[0]>240:(hub/'program.json').unlink()
        inputs=views_common.Inputs(self.root,self.config,self.inputs.binding,hub)
        with mock.patch.object(hosted,'load_inputs',return_value=inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'program_collect',side_effect=collect), \
             mock.patch.object(hosted,'program_links'),mock.patch.object(flow,'hosted_settings',return_value=({},self.config['hosted'])), \
             mock.patch.object(flow,'program_refresh',side_effect=lambda *a,**k:(copy.deepcopy(doc),None,False,None)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,inputs)
        times=[at for at,_ in cuts];self.assertEqual(len(times),3,times)
        # It read the machine every thirty seconds, and a load that only wobbled was no other cut.
        self.assertGreaterEqual(len([at for at in passes if 5<at<=100]),3)
        self.assertTrue(times[0]<5 and 100<times[1]<=160 and 200<times[2]<=205,times)
        self.assertGreaterEqual(round(times[1]-max(at for at in passes if at<=100.25),6),30,'the change waited for the next confirmation')
        self.assertEqual([[claim['slots'] for claim in value['machine']['running']] for _,value in cuts],[[3,2],[3,2,4],[3,2,4]])
        self.assertEqual(cuts[0][1]['machine']['running'][1]['stories'],['APP-1'])
        said=json.dumps([value for _,value in cuts]).lower()
        for private in ('planted',own.lower()):self.assertNotIn(private,said)
        # A fingerprint or a time may hold the same digits.
        self.assertNotRegex(said,rf'(?<![0-9a-f.]){os.getpid()}(?![0-9a-f])')

    def prepare_hub(self,hub):
        gen=self.root/'generation';gen.mkdir()
        return SimpleNamespace(config='views.json',binding='binding.json',state_dir=str(hub),key='program.p',generation=str(gen),resume=False,
                               program_plan='docs/plans/p/plan.md')

    def test_a_run_s_file_moving_while_the_cut_is_made_never_starts_it_again(self):
        file=json.loads((ROOT/'tests/delivery_views_page/lane-run-file.json').read_text());(self.state/'lane-runs').mkdir()
        self.journal('lane.run.started',{'run':file['run'],'kind':'check','head':file['head'],'total':5},lane='lane-1')
        project=hosted.public.project
        def moving(*args,**given):
            hosted.atomic(self.state/'lane-runs'/'APP-1.json',{**file,'done':4});return project(*args,**given)
        hosted.atomic(self.state/'lane-runs'/'APP-1.json',file)
        with mock.patch.object(hosted.public,'project',side_effect=moving):value=hosted.collect(self.inputs)
        self.assertEqual(value['laneRuns']['APP-1']['done'],3)
        self.assertNotEqual(hosted.collect(self.inputs)['sourceFingerprint'],value['sourceFingerprint'])

    def local(self):
        """The data the local live view renders from the record as it stands, the sources `collect` reads."""
        doc=render.review_state.show(self.state)
        return render.line_map_data(doc,{},self.config,theme_key='hosted-delivery',history=None,repository=self.root,
            plan=render.read_plan_block(self.state,doc),needs=render.read_needs_block(self.state),
            files=render.read_lane_changes_block(self.state))

    def journal(self,kind,data,**entry):
        lines=(self.state/'journal.jsonl').read_text().splitlines()
        lines.append(json.dumps({'id':len(lines)+1,'at':f'2026-11-15T00:00:0{len(lines)}Z','kind':kind,'lane':None,
                                 'subject':'APP-1','data':data,**entry}))
        (self.state/'journal.jsonl').write_text('\n'.join(lines)+'\n')

    def test_a_diagnostic_past_the_bound_then_a_merge_and_a_close_publish_each_cut_as_the_local_view_reads_them(self):
        arguments=self.prepare_watch();api=FakeAPI();diagnostic=('abcd '*40000)[:164896];pairs=[]
        def step(published):
            if published is None:return
            pairs.append((published,self.local()))
            if len(pairs)==1:self.journal('candidate.stopped',{'reason':'sync_step_failed','detail':diagnostic})
            elif len(pairs)==2:
                self.document['planned']=[];self.document['queue']=[{'order':1,'subject':'APP-1','title':'Work','lane':'lane-1',
                    'stage':'merged','head':'c'*40,'syncedHead':None,'leadInputs':[],'reportedRounds':None,'runId':None,'checks':[]}]
                self.write_state()
                self.journal('candidate.merged',{'head':'c'*40})
            elif len(pairs)==3:self.journal('delivery.closed',{})
            else:(self.state/'state.json').unlink()
        self.watched(arguments,api,step)
        self.assertEqual(len(pairs),4)
        # Each cut is the local view's own data, its one long text cut, on status, counts, decisions and the final head.
        for published,local in pairs:
            self.assertEqual({key:value for key,value in published.items() if key not in ('schemaVersion','sourceFingerprint')},
                             hosted.public.bounded(local))
        last=pairs[-1][0]['document']
        self.assertEqual([entry['kind'] for entry in last['journal']],['candidate.stopped','candidate.merged','delivery.closed'])
        self.assertEqual(last['journal'][0]['data']['detail'],diagnostic[:64999]+' … (164,896 characters; the record holds them whole)')
        self.assertEqual((last['state']['queue'][0]['stage'],last['state']['queue'][0]['head'],last['journal'][1]['data']['head']),('merged','c'*40,'c'*40))
        self.assertEqual(json.loads((self.state/'journal.jsonl').read_text().splitlines()[0])['data']['detail'],diagnostic)

    def test_a_watcher_retrying_a_text_past_the_bound_catches_up_on_its_own_link_once_the_cut_bounds_it(self):
        arguments=self.prepare_watch();api=FakeAPI();states=[]
        def step(published):
            if len(states)==1 and published is None:
                now=hosted.status(self.state,self.config['hosted'],'APP-1')
                if now['state']!='retrying':return
                kept=(self.state/'state.json').read_bytes();(self.state/'state.json').unlink();states.extend((now,kept))
            elif published is not None and not states:
                states.append(hosted.status(self.state,self.config['hosted'],'APP-1'))
                self.journal('candidate.stopped',{'reason':'sync_step_failed','detail':'d'*164896})
        # Under the old projection, which bounded nothing, the cut is refused, and the watcher retries it.
        with mock.patch.object(hosted.public,'bounded',side_effect=lambda value:value):
            self.watched(arguments,api,step)
        first,stalled,kept=states
        self.assertEqual((stalled['state'],stalled['code']),('retrying','snapshot.text_bound'))
        journal=(self.state/'journal.jsonl').read_bytes()
        # The fixed generation's watcher publishes the same record on the same link, its journal untouched.
        render.review_state._write_atomically(self.state/'state.json',kept.decode())
        def done(published):
            now=hosted.status(self.state,self.config['hosted'],'APP-1')
            if now['state']=='current':states.append(now);(self.state/'state.json').unlink()
        self.watched(arguments,api,done)
        self.assertEqual(states[-1]['state'],'current')
        self.assertEqual(states[-1]['url'],first['url'])
        last=[json.loads(call[2]) for call in api.calls if call[1]=='snapshots'][-1]
        self.assertEqual(last['document']['journal'][-1]['data']['detail'],'… (164,896 characters; the record holds them whole)')
        self.assertEqual((self.state/'journal.jsonl').read_bytes(),journal)

    def test_a_publishing_token_the_cut_would_split_never_reaches_the_hosted_page_in_part(self):
        arguments=self.prepare_watch();api=FakeAPI();states=[]
        def step(published):
            if published is not None and not states:
                states.append(published)
                self.journal('candidate.stopped',{'reason':'sync_step_failed','detail':'x '*32495+TOKEN+' x'*50000})
            elif published is not None:states.append(published);(self.state/'state.json').unlink()
        self.watched(arguments,api,step)
        bodies=[call[2].decode() if isinstance(call[2],bytes) else call[2] for call in api.calls if call[1]=='snapshots']
        self.assertEqual(len(bodies),2)
        self.assertTrue(all(TOKEN[:4] not in body for body in bodies))
        self.assertIn('characters; the record holds them whole)',bodies[-1])

    def test_permanent_remote_error_halts_ordinary_network_retries(self):
        arguments=self.prepare_watch();api=FakeAPI();api.code='unauthorized';clock=[0.0]
        def sleep(seconds):
            clock[0]+=seconds
            if clock[0]>65:(self.state/'state.json').unlink()
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(arguments,self.inputs)
        self.assertEqual(len(api.calls),1)
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['code'],'unauthorized')

    def test_real_collection_child_and_run_commands_receive_no_configured_credentials(self):
        arguments=self.prepare_watch();self.document['planned'][0]['runId']='run-1';self.write_state()
        raw=copy.deepcopy(CFG);raw['scrubEnv']=['OTHER_CREDENTIAL']
        raw['runs']={'argv':[sys.executable,'-c',"import os,json; assert 'FIXTURE_PUBLISH_TOKEN' not in os.environ; assert 'OTHER_CREDENTIAL' not in os.environ; print(json.dumps(dict(runs=[])))"],'timeoutSeconds':3}
        (self.root/'views.json').write_text(json.dumps(raw))
        (self.root/'sitecustomize.py').write_text("import os\nif 'FIXTURE_PUBLISH_TOKEN' in os.environ or 'OTHER_CREDENTIAL' in os.environ: os._exit(99)\n")
        inputs=views_common.Inputs(self.root,views_common.validate_config(raw),{'state':{'directory':'state'}},self.state)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'OTHER_CREDENTIAL':'SECOND_CANARY','PYTHONPATH':str(self.root)}):
            value=hosted.child_collect(arguments,inputs)
        self.assertEqual(value['runs']['run-1'],{'runId':'run-1','unavailable':True})
        self.assertNotIn(TOKEN,json.dumps(value));self.assertNotIn('SECOND_CANARY',json.dumps(value))
        self.assertEqual(hosted.CHILDREN,set())


    def test_a_real_collection_child_hands_its_watcher_the_base_an_in_process_collection_keeps(self):
        """A watcher remakes a held cut from the fingerprint base its child collection hands back: the real child gives
        the base an in-process collection of the same inputs keeps, under its cut's own fingerprint, and nothing else."""
        arguments=self.prepare_watch();hosted.BASES.clear();self.addCleanup(hosted.BASES.clear)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            value=hosted.child_collect(arguments,self.inputs)
        handed=dict(hosted.BASES);hosted.BASES.clear()
        # From where the child runs, which its relative configuration and binding paths are read against.
        with contextlib.chdir(self.root):kept=hosted.collect(self.inputs,arguments)
        self.assertEqual(list(handed),[value['sourceFingerprint']])
        self.assertEqual(value['sourceFingerprint'],kept['sourceFingerprint'])
        self.assertEqual(handed,hosted.BASES)

class KeptTests(unittest.TestCase):
    """A watcher's kept reads: decision 1's three properties, and that an unchanged file isn't read again."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name).resolve()/'state.json';self.path.write_text('{"value":1}')
        self.kept=hosted.Kept();real=hosted.regular;self.reads=[]
        def counted(path,*args):self.reads.append(path.name);return real(path,*args)
        self.enterContext(mock.patch.object(hosted,'regular',side_effect=counted))
    def value(self):
        return self.kept.derive('value',[self.path],100,lambda data:json.loads(data[0]))
    def replace(self,text,*,like):
        """Replace the file with `text` by a rename, giving the new file the size and times of `like`'s stat."""
        other=self.path.with_name('.other');other.write_text(text)
        os.utime(other,ns=(like.st_atime_ns,like.st_mtime_ns));os.replace(other,self.path)
    def test_an_unchanged_file_is_read_once(self):
        self.assertEqual([self.value(),self.value(),self.value()],[{'value':1}]*3)
        self.assertEqual(self.reads,['state.json'])
    def test_a_replace_with_the_same_size_and_time_but_a_new_inode_is_read_again(self):
        self.assertEqual(self.value(),{'value':1});before=os.stat(self.path)
        self.replace('{"value":2}',like=before);after=os.stat(self.path)
        self.assertEqual((after.st_size,after.st_mtime_ns),(before.st_size,before.st_mtime_ns));self.assertNotEqual(after.st_ino,before.st_ino)
        self.assertEqual(self.value(),{'value':2});self.assertEqual(self.reads,['state.json']*2)
    def test_a_replace_after_the_bytes_are_read_and_before_the_read_returns_is_read_again_next_time(self):
        real=hosted.regular
        def replaced(path,*args):
            held=real(path,*args);self.replace('{"value":2}',like=os.stat(path));return held
        with mock.patch.object(hosted,'regular',side_effect=replaced):self.assertEqual(self.value(),{'value':1})
        self.assertEqual(self.value(),{'value':2})
    def test_an_append_between_the_key_and_the_read_is_read_again_next_time(self):
        """The key is taken before the read, so bytes that land between them make a key older than the bytes: the next
        pass reads the file again, never a key newer than what it keeps."""
        journal=self.path.with_name('journal.jsonl');journal.write_bytes(b'{"id":1}\n');real=os.fstat
        def appending(descriptor):
            taken=real(descriptor)
            with journal.open('ab') as stream:stream.write(b'{"id":2}\n')
            return taken
        lines=lambda:self.kept.derive('lines',[journal],100,lambda data:data[0].decode().split())
        with mock.patch.object(hosted.os,'fstat',side_effect=appending):self.assertEqual(lines(),['{"id":1}','{"id":2}'])
        self.assertEqual(lines(),['{"id":1}','{"id":2}']);self.assertEqual(self.reads,['journal.jsonl']*2)
        self.assertEqual(lines(),['{"id":1}','{"id":2}']);self.assertEqual(self.reads,['journal.jsonl']*2)
    def test_a_caller_that_changes_what_it_was_handed_leaves_the_next_callers_copy_untouched(self):
        self.value()['value']=99
        self.assertEqual(self.value(),{'value':1})
        sidecar=self.path.with_name(hosted.TERMINAL);sidecar.write_text('{"spec":"x"}')
        hosted.read_json(sidecar,kept=self.kept)['spec']='changed'
        self.assertEqual(hosted.read_json(sidecar,kept=self.kept),{'spec':'x'})
    def test_a_link_is_refused_even_where_its_target_was_kept(self):
        self.value();target=self.path.with_name('target.json');target.write_text('{"value":1}')
        link=self.path.with_name('.link');link.symlink_to(target.name);os.replace(link,self.path)
        with self.assertRaisesRegex(hosted.PublishError,'^sidecar_unsafe$'):self.value()
    def test_a_removed_file_reads_as_none_and_a_refusal_is_never_kept(self):
        self.path.unlink();self.assertIsNone(self.kept.derive('gone',[self.path],100,lambda data:data[0]))
        self.path.write_text('not json')
        for _ in range(2):
            with self.assertRaises(ValueError):self.value()
        # The absent file was asked for once; the bad bytes are read once and parsed, and refused, on each call.
        self.assertEqual(self.reads,['state.json']*2)
        self.path.write_text('{"value":3}');self.assertEqual(self.value(),{'value':3})


    def record(self,*,closed):
        """A record beside `self.path` (its state), closed by entry 1 when `closed`, else open."""
        state=render.review_state.initial_state('Kept')
        if closed:state['meta']['closing']={'started':{'entry':1,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':1,'at':'2026-11-15T00:00:01Z'}}
        self.path.write_text(json.dumps(state))
        self.path.with_name('journal.jsonl').write_text(json.dumps({'id':1,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}})+'\n')
        return self.path.parent
    def finished(self,directory):
        worked=[];real=hosted.finished_entry
        def counted(document):worked.append(True);return real(document)
        with mock.patch.object(hosted,'finished_entry',side_effect=counted):return self.kept.finished(directory),len(worked)
    def test_a_records_finished_entry_is_worked_out_once_while_its_files_keep_their_keys(self):
        directory=self.record(closed=True)
        self.assertEqual([self.finished(directory) for _ in range(3)],[(1,1),(1,0),(1,0)])
    def test_a_records_finished_entry_is_worked_out_again_for_a_state_with_the_same_size_and_time_but_a_new_inode(self):
        """Decision 1's key holds the inode: a state replaced with the same size and time, its close's finish mark gone
        by an edit that keeps the length, is worked out again."""
        directory=self.record(closed=True);self.assertEqual(self.finished(directory),(1,1))
        before=os.stat(self.path);text=self.path.read_text().replace('"finished"','"finishex"')
        self.replace(text,like=before);self.assertNotEqual(os.stat(self.path).st_ino,before.st_ino)
        self.assertEqual(self.finished(directory),(None,1))
    def test_a_records_finished_entry_is_worked_out_again_after_a_replace_during_its_read(self):
        """Decision 1's key is taken before the read: a state replaced after its bytes are read, before the read returns,
        is worked out again on the next call."""
        directory=self.record(closed=True);real=hosted.regular;text=self.path.read_text().replace('"finished"','"finishex"')
        def replaced(path,*args):
            held=real(path,*args)
            if path.name=='state.json':self.replace(text,like=os.stat(path))
            return held
        with mock.patch.object(hosted,'regular',side_effect=replaced):self.finished(directory)
        # Kept under the key taken before the replace, so the next call works it out again from the new state.
        self.assertEqual(self.finished(directory),(None,1))
    def test_a_caller_that_changes_its_copy_of_the_record_leaves_the_kept_finished_entry_untouched(self):
        """Decision 1's copy: what a caller is handed of the record is its own, so changing it changes no kept value."""
        directory=self.record(closed=True);self.assertEqual(self.finished(directory),(1,1))
        handed=self.kept.derive(('record',str(directory)),[directory/'state.json',directory/'journal.jsonl'],hosted.public.MAX_SOURCE_BYTES,
                                lambda data:hosted.parsed_record(*data))
        handed['state']['meta']['closing']={};handed['journal'].clear()
        self.assertEqual(self.finished(directory),(1,0))
        self.assertEqual(hosted.finished_entry(self.kept.record(directory)),1)

class ProcessTests(unittest.TestCase):
    run_quietly=True
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();subprocess.run(['git','init','-q',str(self.root)],check=True);quieten(self.root)
        self.state=self.root/'state';self.state.mkdir();self.gen=self.root/'generation';self.gen.mkdir()
        (self.state/'state.json').write_text(json.dumps(render.review_state.initial_state('Process fixture')))
        (self.state/'journal.jsonl').write_text('')
        (self.root/'views.json').write_text(json.dumps(CFG));(self.root/'binding.json').write_text(json.dumps({'state':{'directory':'state'}}))
        self.arguments=['--config','views.json','--binding','binding.json','--key','APP-1','--generation',str(self.gen)]
    def launch(self):
        child=subprocess.Popen([sys.executable,'-B',str(SCRIPT),'watch',*self.arguments],cwd=self.root,
            env={k:v for k,v in os.environ.items() if k!='FIXTURE_PUBLISH_TOKEN'},stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        def cleanup():
            if child.poll() is None:child.terminate()
            child.communicate(timeout=5)
        self.addCleanup(cleanup)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            if (self.state/hosted.OWNER).exists() and (self.state/hosted.STATUS).exists() and hosted.read_json(self.state/hosted.STATUS).get('code')=='credential_invalid':return child
            if child.poll() is not None:self.fail(child.communicate())
            time.sleep(.02)
        self.fail('watch did not record its owned PID')
    def test_missing_record_and_generation_self_exit_without_fixture_cleanup(self):
        for removed in ('state.json','generation'):
            with self.subTest(removed=removed):
                child=self.launch()
                self.assertTrue(hosted.process_matches(hosted.read_json(self.state/hosted.OWNER)))
                if removed=='state.json':(self.state/'state.json').unlink()
                else:self.gen.rmdir()
                child.wait(timeout=5)
                self.assertEqual(child.returncode,0)
                self.assertFalse(hosted.locked(self.state/hosted.LOCK))
                (self.state/hosted.OWNER).unlink()
                if removed=='state.json':(self.state/'state.json').write_text(json.dumps(render.review_state.initial_state('Restored')))
                else:self.gen.mkdir()
    def watcher(self,archive_root,request):
        """A watcher process on this record with `archive_root`, its final-cut request `request` (bytes) written first."""
        (self.state/hosted.TERMINAL).write_bytes(request)
        child=subprocess.Popen([sys.executable,'-B',str(SCRIPT),'watch',*self.arguments,'--archive-root',str(archive_root)],cwd=self.root,
            env={k:v for k,v in os.environ.items() if k!='FIXTURE_PUBLISH_TOKEN'},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        def cleanup():
            if child.poll() is None:child.terminate()
            child.wait(timeout=5)
        self.addCleanup(cleanup)
        return child
    def request(self,until):
        at=int(time.time()*1000)
        return json.dumps({'spec':'hosted-terminal/1','entry':1,'source':'.','recordDigest':'d'*64,'requestedAt':at,'retryUntil':until,
                           'state':'capture-pending','digest':None,'sourceFingerprint':None}).encode()
    def test_an_archives_watcher_whose_request_cant_be_read_exits_and_says_why(self):
        child=self.watcher(self.state,b'{"spec":')
        child.wait(timeout=10)
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['code'],'sidecar_corrupt')
        self.assertFalse(hosted.locked(self.state/hosted.LOCK))
    def test_an_archives_watcher_runs_until_its_window_ends_and_no_longer(self):
        until=int(time.time()*1000)+2500;child=self.watcher(self.state,self.request(until))
        while time.time()*1000<until-1000:
            self.assertIsNone(child.poll(),'the watcher ended before its window');time.sleep(.05)
        child.wait(timeout=10);ended=time.time()*1000
        self.assertGreaterEqual(ended,until);self.assertLess(ended,until+5000)
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['state'],'final-publication-pending')
    def test_a_live_deliverys_watcher_whose_request_cant_be_read_runs_while_its_record_does(self):
        archives=self.root/'archives';archives.mkdir();child=self.watcher(archives,b'{"spec":')
        deadline=time.monotonic()+1.5
        while time.monotonic()<deadline:
            self.assertIsNone(child.poll(),'the live watcher ended with its record open');time.sleep(.05)
        (self.state/'state.json').unlink()
        child.wait(timeout=10)
    def test_stop_checks_process_identity_and_lock_before_signalling(self):
        child=self.launch();record=hosted.read_json(self.state/hosted.OWNER)
        for bad in ({**record,'started':'a different process'},{**record,'scriptDigest':'f'*64}):
            hosted.atomic(self.state/hosted.OWNER,bad)
            self.assertFalse(hosted.process_matches(bad))
            with mock.patch.object(hosted.os,'kill') as kill:
                with self.assertRaisesRegex(hosted.PublishError,'owner_identity_mismatch'):hosted.stop(self.state)
                kill.assert_not_called()
        hosted.atomic(self.state/hosted.OWNER,record)
        reaper=threading.Thread(target=child.wait,daemon=True);reaper.start()
        self.assertTrue(hosted.stop(self.state));reaper.join(1)
        with mock.patch.object(hosted.os,'kill') as kill:
            self.assertFalse(hosted.stop(self.state));kill.assert_not_called()

    def test_status_rejects_corrupt_sidecar_instead_of_echoing_it(self):
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'failed','token':TOKEN})
        with self.assertRaisesRegex(hosted.PublishError,'status_corrupt'):hosted.status(self.state,CFG['hosted'],'APP-1')
        hosted.atomic(self.state/hosted.STATUS,{})
        with self.assertRaisesRegex(hosted.PublishError,'status_corrupt'):hosted.status(self.state,CFG['hosted'],'APP-1')
        for raw in ('null','[]','true','0','""'):
            (self.state/hosted.STATUS).write_text(raw)
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(hosted.PublishError,'sidecar_corrupt'):
                    hosted.status(self.state,CFG['hosted'],'APP-1')
                self.assertEqual((self.state/hosted.STATUS).read_text(),raw)

    def test_null_identity_in_an_otherwise_empty_record_is_not_an_absent_identity(self):
        (self.state/hosted.IDENTITY).write_text('null')
        calls=mock.Mock()
        with self.assertRaisesRegex(hosted.PublishError,'identity_corrupt'):
            hosted.Publisher(self.state,CFG['hosted'],'APP-1',calls)
        self.assertEqual((self.state/hosted.IDENTITY).read_text(),'null');calls.assert_not_called()

    def test_whole_upload_process_deadline_stops_only_its_recorded_child(self):
        self.assertEqual((hosted.CAPTURE_SECONDS,hosted.UPLOAD_SECONDS),(60,30))
        args=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1')
        inputs=views_common.Inputs(self.root,views_common.validate_config(CFG),{},self.state)
        real_popen=subprocess.Popen;started=[]
        def sleeping(command,**kwargs):
            child=real_popen([sys.executable,'-c','import time;time.sleep(30)'],**kwargs);started.append(child);return child
        with mock.patch.object(hosted.subprocess,'Popen',side_effect=sleeping),mock.patch.object(hosted,'UPLOAD_SECONDS',.1):
            with self.assertRaisesRegex(hosted.PublishError,'transport_timeout'):
                hosted.child_transport(args,inputs)('GET','status')
        self.assertEqual(len(started),1);self.assertIsNotNone(started[0].poll());self.assertEqual(hosted.CHILDREN,set())

        args.state_dir=str(self.state)
        started.clear()
        with mock.patch.object(hosted.subprocess,'Popen',side_effect=sleeping),mock.patch.object(hosted,'CAPTURE_SECONDS',.1):
            with self.assertRaisesRegex(hosted.PublishError,'source_unavailable'):hosted.child_collect(args,inputs)
        self.assertEqual(len(started),1);self.assertIsNotNone(started[0].poll());self.assertEqual(hosted.CHILDREN,set())

    def test_cancellation_during_spawn_is_observed_before_normal_child_wait(self):
        args=SimpleNamespace(config='views.json',binding='binding.json',state_dir=str(self.state),key='APP-1')
        inputs=views_common.Inputs(self.root,views_common.validate_config(CFG),{},self.state)
        real_popen=subprocess.Popen;real_stop=hosted.views._stop
        for operation in ('upload','collection'):
            started=[];waiting=[False];stopped_before_wait=[]
            def spawn(command,**kwargs):
                child=real_popen([sys.executable,'-c','import time;time.sleep(30)'],**kwargs);started.append(child)
                original_wait=child.wait
                def wait(*a,**kw):waiting[0]=True;return original_wait(*a,**kw)
                child.wait=wait
                # Deterministically cancel before the caller can register this
                # actual process; no monitor or normal timeout can win the race.
                hosted.CANCELLED.set()
                return child
            def stop(process,**kwargs):
                stopped_before_wait.append(not waiting[0]);return real_stop(process,**kwargs)
            hosted.CANCELLED.clear()
            try:
                with self.subTest(operation=operation),mock.patch.object(hosted.subprocess,'Popen',side_effect=spawn), \
                     mock.patch.object(hosted.views,'_stop',side_effect=stop),mock.patch.object(hosted,'UPLOAD_SECONDS',.1), \
                     mock.patch.object(hosted,'CAPTURE_SECONDS',.1):
                    if operation=='upload':
                        with self.assertRaisesRegex(hosted.PublishError,'^source_missing$'):
                            hosted.child_transport(args,inputs)('GET','status')
                    else:
                        with self.assertRaisesRegex(hosted.PublishError,'^source_unavailable$'):
                            hosted.child_collect(args,inputs)
                    self.assertEqual(len(started),1);self.assertIsNotNone(started[0].poll())
                    self.assertEqual(hosted.CHILDREN,set());self.assertTrue(stopped_before_wait[0])
                    for stream in (started[0].stdin,started[0].stdout):
                        self.assertTrue(stream is None or stream.closed)
            finally:
                hosted.CANCELLED.clear()
                for child in started:
                    if child.poll() is None:real_stop(child)
                    child.wait(timeout=2)
                    for stream in (child.stdin,child.stdout):
                        if stream is not None:stream.close()

    def test_start_adopts_same_owner_and_old_retry_is_not_replayed_on_restart(self):
        hosted.atomic(self.state/hosted.RETRY,{'nonce':'a'*64,'resume':True})
        child=self.launch()
        identity=hosted.read_json(self.state/hosted.IDENTITY)
        self.assertIsNone(identity['sessionRequest'])
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['code'],'credential_invalid')
        args=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1',generation=str(self.gen),resume=False)
        inputs=views_common.Inputs(self.root,views_common.validate_config(CFG),{},self.state)
        result=hosted.start(args,inputs)
        self.assertEqual(hosted.read_json(self.state/hosted.OWNER)['pid'],child.pid)
        self.assertEqual(result['state'],'failed')

    def test_generation_switch_exits_and_normal_start_retains_public_identity(self):
        alias=self.root/'current';alias.symlink_to(self.gen,target_is_directory=True)
        self.arguments[-1]=str(alias);child=self.launch()
        original=hosted.read_json(self.state/hosted.IDENTITY)['publicId']
        replacement=self.root/'replacement';replacement.mkdir();alias.unlink();alias.symlink_to(replacement,target_is_directory=True)
        child.wait(timeout=5)
        command=[sys.executable,'-B',str(SCRIPT),'start',*self.arguments]
        done=subprocess.run(command,cwd=self.root,env={k:v for k,v in os.environ.items() if k!='FIXTURE_PUBLISH_TOKEN'},
                            capture_output=True,text=True,timeout=8,start_new_session=True)
        self.addCleanup(lambda:hosted.stop(self.state))
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        self.assertEqual(hosted.read_json(self.state/hosted.IDENTITY)['publicId'],original)
        self.assertNotEqual(hosted.read_json(self.state/hosted.OWNER)['pid'],child.pid)

    def launch_active(self,kind):
        sentinel=self.root/'active-child.pid'
        if sentinel.exists():sentinel.unlink()
        if kind=='collection':
            state=render.review_state.initial_state('Active collector')
            state['planned']=[{'subject':'APP-1','title':'Active','lane':None,'stage':'building','runId':'run-1'}]
            (self.state/'state.json').write_text(json.dumps(state))
            run=self.root/'runs.py';run.write_text(f'import os,time\nfrom pathlib import Path\nPath({str(sentinel)!r}).write_text(str(os.getpid()))\ntime.sleep(30)\n')
            config=copy.deepcopy(CFG);config['runs']={'argv':[sys.executable,str(run)],'timeoutSeconds':30}
            (self.root/'views.json').write_text(json.dumps(config))
            connection='''
import http.client,io,json
class Response:
 def __init__(self,status,value):self.status=status;self.data=io.BytesIO(json.dumps(value).encode())
 def read1(self,size):return self.data.read(size)
 def getheader(self,name,default=''):return 'application/json'
class Connection:
 sock=None
 def __init__(self,*a,**kw):pass
 def request(self,method,path,body=None,headers=None):
  if path.endswith('/status'):self.response=Response(404,dict(error='not_found'))
  else:
   request=json.loads(body);self.response=Response(200,dict(protocolVersion='hosted-delivery-api/1',deliveryKey=request['deliveryKey'],ownerId=request['ownerId'],epoch=1,sequence=0,leaseUntil=9999999999999,receipt=None))
 def getresponse(self):return self.response
 def close(self):pass
http.client.HTTPSConnection=Connection
'''
        else:
            (self.root/'views.json').write_text(json.dumps(CFG))
            connection=f'''
import http.client,os,time
from pathlib import Path
class Connection:
 def __init__(self,*a,**kw):pass
 def request(self,*a,**kw):Path({str(sentinel)!r}).write_text(str(os.getpid()));time.sleep(30)
 def close(self):pass
http.client.HTTPSConnection=Connection
'''
        (self.root/'sitecustomize.py').write_text(connection)
        child=subprocess.Popen([sys.executable,'-B',str(SCRIPT),'watch',*self.arguments],cwd=self.root,
            env={**os.environ,'FIXTURE_PUBLISH_TOKEN':TOKEN,'PYTHONPATH':str(self.root)},
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        recorded=[None,None]
        def cleanup():
            if child.poll() is None:child.terminate()
            try:child.communicate(timeout=2)
            except subprocess.TimeoutExpired:child.kill();child.communicate(timeout=2)
            pid,started=recorded
            if pid and hosted.process_started(pid)==started:
                with contextlib.suppress(ProcessLookupError):os.kill(pid,signal.SIGKILL)
        self.addCleanup(cleanup)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            if sentinel.exists():
                pid=int(sentinel.read_text());recorded[:]=[pid,hosted.process_started(pid)]
                self.assertIsNone(child.poll());self.assertIsNotNone(recorded[1])
                self.assertTrue(hosted.locked(self.state/hosted.LOCK))
                return child,pid
            if child.poll() is not None:self.fail(child.communicate())
            time.sleep(.02)
        self.fail('fixture did not observe an active owned child')

    def test_active_child_is_reaped_on_stop_and_source_or_generation_loss(self):
        for mode,kind in [('source','request'),('generation','collection'),('stop','request')]:
            with self.subTest(mode=mode):
                child,pid=self.launch_active(kind)
                if mode=='source':(self.state/'state.json').unlink()
                elif mode=='generation':self.gen.rmdir()
                else:
                    reaper=threading.Thread(target=child.wait,daemon=True);reaper.start()
                    self.assertTrue(hosted.stop(self.state));reaper.join(1)
                child.wait(timeout=5)
                self.assertEqual(child.returncode,0)
                deadline=time.monotonic()+5
                while hosted.process_started(pid) is not None and time.monotonic()<deadline:time.sleep(.02)
                self.assertIsNone(hosted.process_started(pid));self.assertFalse(hosted.locked(self.state/hosted.LOCK))
                if mode=='source':(self.state/'state.json').write_text(json.dumps(render.review_state.initial_state('Restored')))
                if mode=='generation':self.gen.mkdir()
                # The fake service returns a fresh epoch per fixture; keep each
                # process scenario's private sidecars independent as production
                # identity recovery is covered separately by the protocol tests.
                for name in (hosted.IDENTITY,hosted.STATUS,hosted.OWNER):
                    with contextlib.suppress(FileNotFoundError):(self.state/name).unlink()

class WatcherEnvironmentTests(unittest.TestCase):
    """Which scrubbed names a watcher keeps: the publishing credential always; the forge credentials the binding's
    `state.forgeSnapshot` passes with --token-env and --user-env only for a hub's watcher (--program-plan) or a
    member's watcher that publishes its hub (--hub-command), so the hub's watcher it starts holds them too. A plain
    delivery watcher keeps none of them."""
    def test_only_a_hub_or_a_member_publishing_its_hub_keeps_the_forge_credentials(self):
        inputs=SimpleNamespace(config={'scrubEnv':['FORGE_X','FORGE_USER','OTHER'],'hosted':CFG['hosted']},
            binding={'state':{'forgeSnapshot':{'argv':['python3','snapshot.py','--kind','github','--token-env','FORGE_X',
                                                       '--user-env=FORGE_USER']}}})
        token=CFG['hosted']['tokenEnv']
        values={'FORGE_X':'x','FORGE_USER':'u','OTHER':'o',token:TOKEN}
        cases={'delivery':(SimpleNamespace(),set()),
               'program':(SimpleNamespace(program_plan='docs/plans/admin/plan.md'),{'FORGE_X','FORGE_USER'}),
               'member publishing its hub':(SimpleNamespace(hub_command='["program-view"]'),{'FORGE_X','FORGE_USER'})}
        with mock.patch.dict(os.environ,values):
            for name,(arguments,kept) in cases.items():
                with self.subTest(name):
                    self.assertEqual(hosted.forge_credentials(arguments,inputs),kept)
                    environment=hosted.watcher_environment(arguments,inputs)
                    self.assertEqual(environment[token],TOKEN)
                    self.assertEqual({key for key in ('FORGE_X','FORGE_USER','OTHER') if key in environment},kept)

    def test_a_hub_watchers_request_child_gets_no_forge_credential_and_keeps_the_publishing_token(self):
        # The hub's watcher keeps GH_TOKEN for its forge snapshot; the child that talks to the hosted service never
        # needs it, scrubEnv listing it or not.
        token=CFG['hosted']['tokenEnv']
        inputs=SimpleNamespace(root=Path('.'),state_directory=Path('state'),
            config={'scrubEnv':['OTHER'],'hosted':CFG['hosted']},
            binding={'state':{'forgeSnapshot':{'argv':['python3','-B','snapshot.py','--kind','github','--token-env','GH_TOKEN']}}})
        arguments=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1',program_plan='docs/plans/admin/plan.md')
        self.assertEqual(hosted.forge_credentials(arguments,inputs),{'GH_TOKEN'})
        self.assertNotIn('GH_TOKEN',inputs.config['scrubEnv'])
        started=[]
        def spawn(command,**kwargs):
            started.append(kwargs['env']);raise OSError('no child here')
        with mock.patch.dict(os.environ,{'GH_TOKEN':'forge','OTHER':'o',token:TOKEN}), \
             mock.patch.object(hosted.subprocess,'Popen',side_effect=spawn):
            with self.assertRaises(OSError):hosted.child_transport(arguments,inputs)('GET','status')
        self.assertEqual(len(started),1)
        # Names only, never the environment itself, which holds this machine's own credentials.
        self.assertEqual(sorted({'GH_TOKEN','OTHER'}&set(started[0])),[]);self.assertTrue(started[0].get(token)==TOKEN)
        # The publishing token stays even where the forge's --token-env or scrubEnv names it.
        inputs.config['scrubEnv']=['OTHER',token]
        inputs.binding['state']['forgeSnapshot']['argv'][-1]=token
        self.assertEqual(hosted.forge_credentials(arguments,inputs),{token})
        with mock.patch.dict(os.environ,{'OTHER':'o',token:TOKEN}), \
             mock.patch.object(hosted.subprocess,'Popen',side_effect=spawn):
            with self.assertRaises(OSError):hosted.child_transport(arguments,inputs)('GET','status')
        self.assertEqual(('OTHER' in started[1],started[1].get(token)==TOKEN),(False,True))

if __name__=='__main__':unittest.main()
