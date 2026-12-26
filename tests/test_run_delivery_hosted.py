"""Owned hosted lifecycle and terminal/archive boundaries; local proof only."""
from __future__ import annotations
import collections
import copy
import atexit
import contextlib
import hashlib
import importlib.util
import io
import json
import inspect
import os
import subprocess
import signal
import shutil
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_delivery_views_hosted import hosted, CFG, TOKEN, VALID, FakeAPI
from tests import test_delivery_views_hosted as publisher_fixtures
from tests.delivery_views_fixtures import render, views_common
from tests.quiet_git import quieten

ROOT=Path(__file__).resolve().parents[1]
_spec=importlib.util.spec_from_file_location('run_delivery_hosted_flow',ROOT/'skills/run-delivery/scripts/run_delivery.py')
flow=importlib.util.module_from_spec(_spec);sys.modules[_spec.name]=flow;_spec.loader.exec_module(flow)

OWNED=set()
REAL_POPEN=subprocess.Popen
def starts_into(started):
    """A stand-in for Popen that records each background start in `started`, while git still runs: the hub's folder is
    resolved by asking git for the main checkout."""
    return lambda argv,**kw:REAL_POPEN(argv,**kw) if argv[:1]==['git'] else started.append((argv,kw))
def stop_owned():
    for directory in tuple(OWNED):
        with contextlib.suppress(OSError,hosted.PublishError):hosted.stop(directory)
atexit.register(stop_owned)

class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.live=self.root/'live';self.live.mkdir()
        self.archives=self.root/'archives';self.archive=self.archives/'closed'/'state';self.archive.mkdir(parents=True)
        self.config=views_common.validate_config(CFG);self.api=FakeAPI()
        self.publisher=hosted.Publisher(self.live,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        self.document={'state':render.review_state.initial_state('Terminal delivery'),'journal':[]}
        self.document['journal']=[{'id':10,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}}]
        self.document['state'].setdefault('meta',{})['closing']={'started':{'entry':10,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':10,'at':'2026-11-15T00:00:01Z'}}
        (self.archive/'state.json').write_text(json.dumps(self.document['state']))
        (self.archive/'journal.jsonl').write_text(json.dumps(self.document['journal'][0])+'\n')
    def request(self):
        return hosted.request_terminal(self.live,self.archive,self.archives,10,self.document)
    def payload(self):
        return hosted.public.project(self.document,{},self.config,source_fingerprint='f'*64)
    def test_finished_close_mark_is_required_and_pending_cut_is_durable_before_transport(self):
        unfinished=copy.deepcopy(self.document);unfinished['state']['meta']['closing'].pop('finished')
        with self.assertRaises(hosted.PublishError):hosted.request_terminal(self.live,self.archive,self.archives,10,unfinished)
        intent=self.request()
        self.assertEqual(intent['state'],'capture-pending')
        self.assertEqual(hosted.read_json(self.archive/hosted.TERMINAL)['entry'],10)
        self.assertEqual(self.api.calls,[])
        self.assertEqual(hosted.FINAL_RETRY_SECONDS,600)
    def test_terminal_ack_is_bound_to_digest_and_finished_entry_and_mirrored_without_credentials(self):
        self.request()
        result=hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        self.assertEqual(result['state'],'final-published')
        info=hosted.archive_status(self.archive)
        self.assertEqual(info['state'],'final-published');self.assertTrue(info['url'].endswith(self.publisher.identity['publicId']))
        terminal=hosted.read_json(self.archive/hosted.TERMINAL)
        self.assertEqual(terminal['state'],'published');self.assertEqual(terminal['digest'],self.publisher.identity['receipt']['digest'])
        for path in self.archive.glob('hosted-*.json'):self.assertNotIn(TOKEN,path.read_text())
    def test_lost_terminal_ack_and_archive_retry_preserve_exact_body_and_identity(self):
        self.request();self.publisher.step(lambda:copy.deepcopy(VALID))
        self.api.lose=True
        with self.assertRaises(hosted.PublishError):hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-publication-pending')
        identity=hosted.read_json(self.archive/hosted.IDENTITY);self.assertIsNotNone(identity['pending'])
        path=self.archive/(hosted.PENDING_PREFIX+identity['pending']['digest']+'.json')
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),identity['pending']['digest'])
        retry=hosted.Publisher(self.archive,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        result=hosted.terminal_step(retry,lambda:(_ for _ in ()).throw(AssertionError('frozen body must be reused')),self.archive)
        self.assertEqual(result['state'],'final-published')
        self.assertEqual(retry.identity['publicId'],identity['publicId'])
    def test_corrupt_or_unreferenced_pending_material_is_not_archived_as_current(self):
        self.request();(self.live/'hosted-pending-unrelated.json').write_text('unrelated')
        hosted.mirror_hosted(self.live,self.archive)
        self.assertFalse((self.archive/'hosted-pending-unrelated.json').exists())
        (self.live/hosted.IDENTITY).write_text('null')
        with self.assertRaises(hosted.PublishError):hosted.mirror_hosted(self.live,self.archive)
    def test_contended_notifications_keep_one_deadline_and_preserve_acknowledged_cut(self):
        (self.live/'state.json').write_text(json.dumps(self.document['state']))
        (self.live/'journal.jsonl').write_text(json.dumps(self.document['journal'][0])+'\n')
        with hosted.lock(self.live/hosted.CONTROL):
            intent=hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=0)
            notice=self.live/(hosted.TERMINAL_NOTICE_PREFIX+'10.json');before=notice.read_bytes()
            self.assertFalse((self.live/hosted.TERMINAL).exists())
            self.assertEqual(hosted.read_terminal(self.live,self.archives),intent)
            with mock.patch.object(hosted.time,'time',return_value=time.time()+100):
                repeated=hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=0)
            self.assertEqual(repeated,intent);self.assertEqual(notice.read_bytes(),before)
            result=hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
            self.assertEqual(result['state'],'final-published')
            accepted=(self.archive/hosted.TERMINAL).read_bytes()
            hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=0)
            self.assertEqual((self.archive/hosted.TERMINAL).read_bytes(),accepted)
        self.assertFalse(list(self.archive.glob(hosted.TERMINAL_NOTICE_PREFIX+'*.json')))
    def test_delayed_first_request_cannot_replace_a_newly_acknowledged_archive_cut(self):
        (self.live/'state.json').write_text(json.dumps(self.document['state']))
        (self.live/'journal.jsonl').write_text(json.dumps(self.document['journal'][0])+'\n')
        paused=threading.Event();release=threading.Event();errors=[];original=hosted.atomic
        def atomic(path,value,**kwargs):
            if path==self.archive/hosted.TERMINAL and threading.current_thread().name=='delayed-close':
                paused.set()
                if not release.wait(5):raise AssertionError('close release missing')
            return original(path,value,**kwargs)
        def close():
            try:hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=0)
            except Exception as error:errors.append(error)
        with hosted.lock(self.live/hosted.CONTROL),mock.patch.object(hosted,'atomic',side_effect=atomic):
            thread=threading.Thread(name='delayed-close',target=close);thread.start()
            try:
                self.assertTrue(paused.wait(3))
                result=hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
                self.assertEqual(result['state'],'final-published')
                accepted=(self.archive/hosted.TERMINAL).read_bytes()
                self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')
            finally:release.set();thread.join(5)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
        self.assertEqual((self.archive/hosted.TERMINAL).read_bytes(),accepted)
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')
    def test_corrupt_notification_is_not_absence_and_unselected_notices_are_ignored(self):
        (self.live/'state.json').write_text(json.dumps(self.document['state']))
        (self.live/'journal.jsonl').write_text(json.dumps(self.document['journal'][0])+'\n')
        unrelated=self.live/(hosted.TERMINAL_NOTICE_PREFIX+'11.json');unrelated.write_text('null')
        self.assertIsNone(hosted.read_terminal(self.live,self.archives))
        selected=self.live/(hosted.TERMINAL_NOTICE_PREFIX+'10.json');selected.write_text('null')
        with self.assertRaises(hosted.PublishError):hosted.read_terminal(self.live,self.archives)
        with self.assertRaises(hosted.PublishError):
            hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=0)
        self.assertEqual(selected.read_text(),'null')
        selected.unlink();intent=self.request()
        hosted.atomic(selected,{**intent,'state':'published','digest':'0'*64,'sourceFingerprint':'0'*64})
        with self.assertRaises(hosted.PublishError):hosted.read_terminal(self.live,self.archives)
    def test_concurrent_first_notifications_cannot_replace_the_first_durable_deadline(self):
        (self.live/'state.json').write_text(json.dumps(self.document['state']))
        (self.live/'journal.jsonl').write_text(json.dumps(self.document['journal'][0])+'\n')
        notice=self.live/(hosted.TERMINAL_NOTICE_PREFIX+'10.json')
        ready=threading.Event();created=threading.Event();second_done=threading.Event()
        first=[];results=[];errors=[];original=hosted.atomic;now=time.time()
        def atomic(path,value,**kwargs):
            if path!=notice:return original(path,value,**kwargs)
            if threading.current_thread().name=='first-notice':
                first.append(value)
                if not ready.wait(5):raise AssertionError('second producer missing')
                result=original(path,value,**kwargs);created.set()
                if not second_done.wait(5):raise AssertionError('second producer stuck')
                return result
            ready.set()
            if not created.wait(5):raise AssertionError('first producer stuck')
            try:return original(path,value,**kwargs)
            finally:second_done.set()
        def request():
            try:results.append(hosted.request_terminal(self.live,self.archive,self.archives,10,self.document,timeout=1))
            except Exception as error:errors.append(error)
        with mock.patch.object(hosted,'atomic',side_effect=atomic),mock.patch.object(hosted.time,'time',side_effect=lambda:now if threading.current_thread().name=='first-notice' else now+100):
            threads=[threading.Thread(name=name,target=request) for name in ('first-notice','second-notice')]
            for thread in threads:thread.start()
            for thread in threads:thread.join(8)
        self.assertFalse(any(thread.is_alive() for thread in threads));self.assertEqual(errors,[])
        self.assertEqual(len(results),2);self.assertEqual(hosted.read_json(notice),first[0])
        self.assertTrue(all(row['requestedAt']==first[0]['requestedAt'] for row in results))
    def test_final_retry_window_expires_without_renewing_or_relabelling_completion(self):
        intent=self.request();intent['requestedAt']=1;intent['retryUntil']=600001
        hosted.atomic(self.live/hosted.TERMINAL,intent)
        with mock.patch.object(hosted.time,'time',return_value=601):
            result=hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        self.assertEqual(result['state'],'final-publication-pending');self.assertEqual(self.api.calls,[])
        self.assertIsNone(self.publisher.identity['receipt'])
    def archived(self,journal):
        """The archive's journal as given, its close still the finished entry."""
        (self.archive/'journal.jsonl').write_text(''.join(json.dumps(entry)+'\n' for entry in journal))
    def archive_publisher(self,**kw):
        hosted.mirror_hosted(self.live,self.archive)
        return hosted.Publisher(self.archive,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN],**kw)
    def test_an_archive_written_after_its_close_with_the_same_finished_entry_is_cut_again_and_published(self):
        self.request()
        # A first attempt freezes the cut's body, then fails before the viewer takes it.
        self.api.code='writer_fenced'
        with self.assertRaisesRegex(hosted.PublishError,'^writer_fenced$'):
            hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        frozen=hosted.read_json(self.live/hosted.TERMINAL)['digest'];self.assertIsNotNone(frozen)
        self.api.code=None
        # A file beside the archive and a journal entry after delivery.closed: the close is still the finished entry.
        (self.archive/'closed.json').write_text('{}')
        later={'id':11,'kind':'decision.recorded','at':'2026-11-15T00:00:02Z','subject':None,'lane':None,
               'data':{'text':'Retired','why':'lead-retire'}}
        self.archived([self.document['journal'][0],later])
        retry=self.archive_publisher();calls=len(self.api.calls)
        result=hosted.terminal_step(retry,lambda:hosted.public.project(hosted.record_document(self.archive),{},self.config,
                                                                         source_fingerprint='e'*64),self.archive)
        self.assertEqual(result['state'],'final-published')
        # A body captured afresh is sent without a check of what the viewer holds first: one status call, the step's own.
        self.assertEqual([call[1] for call in self.api.calls[calls:]].count('status'),1)
        self.assertNotEqual(hosted.read_json(self.archive/hosted.TERMINAL)['digest'],frozen)
        intent=hosted.read_json(self.archive/hosted.TERMINAL)
        self.assertEqual((intent['state'],intent['recordDigest']),('published',hosted.record_digest(hosted.record_document(self.archive))))
        sent=json.loads([call for call in self.api.calls if call[1]=='snapshots'][-1][2])
        self.assertEqual([entry['id'] for entry in sent['document']['journal']],[10,11])
    def test_a_second_request_for_the_same_close_on_a_changed_record_is_a_re_cut(self):
        self.request()
        changed=copy.deepcopy(self.document)
        changed['journal'].append({'id':11,'kind':'decision.recorded','at':'2026-11-15T00:00:02Z','subject':None,'lane':None,
                                   'data':{'text':'Retired','why':'lead-retire'}})
        # The live record holds the changed close, so reading it passes through the close's notice.
        (self.live/'state.json').write_text(json.dumps(changed['state']))
        (self.live/'journal.jsonl').write_text(''.join(json.dumps(entry)+'\n' for entry in changed['journal']))
        intent=hosted.request_terminal(self.live,self.archive,self.archives,10,changed)
        self.assertEqual((intent['entry'],intent['recordDigest'],intent['state'],intent['digest'],intent['sourceFingerprint']),
                         (10,hosted.record_digest(changed),'capture-pending',None,None))
        # The sidecar stands over the close's first notice, which still holds the old digest.
        self.assertEqual(hosted.read_terminal(self.live,self.archives),intent)
        self.assertNotEqual(hosted.read_json(self.live/(hosted.TERMINAL_NOTICE_PREFIX+'10.json'))['recordDigest'],intent['recordDigest'])
    def test_a_replaced_or_reopened_close_refuses_and_sends_nothing(self):
        self.request()
        replaced=copy.deepcopy(self.document)
        replaced['state']['meta']['closing']={'started':{'entry':12,'at':'2026-11-15T00:00:03Z'},'finished':{'entry':12,'at':'2026-11-15T00:00:04Z'}}
        reopened=copy.deepcopy(self.document);reopened['state']['meta'].pop('closing')
        for name,document,journal in (('replaced',replaced,[{**self.document['journal'][0],'id':12}]),
                                      ('reopened',reopened,self.document['journal'])):
            with self.subTest(name):
                (self.archive/'state.json').write_text(json.dumps(document['state']));self.archived(journal)
                calls=len(self.api.calls)
                with self.assertRaisesRegex(hosted.PublishError,'^terminal_source_changed$'):
                    hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
                self.assertEqual([call for call in self.api.calls[calls:] if call[1]=='snapshots'],[])
    def test_a_final_cut_the_viewer_already_holds_is_final_and_nothing_is_sent_again(self):
        self.request()
        self.assertEqual(hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)['state'],'final-published')
        # The local copy never learned it: the intent and status say the final is still pending.
        intent=hosted.read_json(self.archive/hosted.TERMINAL);intent['state']='final-publication-pending'
        hosted.atomic(self.archive/hosted.TERMINAL,intent)
        hosted.atomic(self.archive/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'final-publication-pending','code':'final_publication_pending'})
        retry=hosted.Publisher(self.archive,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        calls=len(self.api.calls)
        result=hosted.terminal_step(retry,lambda:self.fail('a frozen cut is not collected again'),self.archive)
        self.assertEqual(result['state'],'final-published')
        self.assertEqual([call[1] for call in self.api.calls[calls:]],['status'])
        self.assertEqual(hosted.read_json(self.archive/hosted.TERMINAL)['state'],'published')
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')
    def frozen_and_failed(self):
        """A final cut whose body an attempt froze, then failed before the viewer took it."""
        self.publisher.step(lambda:copy.deepcopy(VALID));self.request()
        self.api.code='writer_fenced'
        with self.assertRaisesRegex(hosted.PublishError,'^writer_fenced$'):
            hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        self.api.code=None
    def test_a_lapsed_lease_still_reads_a_final_cut_the_viewer_holds(self):
        self.request()
        self.assertEqual(hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)['state'],'final-published')
        intent=hosted.read_json(self.live/hosted.TERMINAL);intent['state']='final-publication-pending'
        hosted.atomic(self.live/hosted.TERMINAL,intent)
        self.api.session_value['leaseUntil']=1;calls=len(self.api.calls)
        retry=hosted.Publisher(self.live,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        self.assertEqual(hosted.terminal_step(retry,lambda:self.fail('nothing is collected'),self.archives)['state'],'final-published')
        self.assertEqual([call[1] for call in self.api.calls[calls:]],['status'])
    def test_a_lapsed_lease_refuses_a_final_cut_the_viewer_lacks_without_resuming(self):
        self.frozen_and_failed()
        self.api.session_value['leaseUntil']=1;calls=len(self.api.calls)
        retry=hosted.Publisher(self.live,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN])
        with self.assertRaisesRegex(hosted.PublishError,'^resume_required$'):
            hosted.terminal_step(retry,lambda:self.fail('nothing is collected'),self.archives)
        self.assertEqual([call[1] for call in self.api.calls[calls:]],['status'])
    def test_a_delivery_whose_lease_lapsed_before_its_close_publishes_its_final_cut_on_a_resumed_retry(self):
        self.request();self.publisher.step(lambda:copy.deepcopy(VALID))
        self.api.session_value['leaseUntil']=1
        with self.assertRaisesRegex(hosted.PublishError,'^resume_required$'):
            hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives)
        retry=self.archive_publisher()
        self.assertEqual(hosted.terminal_step(retry,lambda:self.payload(),self.archive,resume=True)['state'],'final-published')
        self.assertEqual(hosted.read_json(self.archive/hosted.TERMINAL)['state'],'published')
    def test_delayed_old_mirror_cannot_replace_acknowledged_archive(self):
        self.request();paused=threading.Event();release=threading.Event();errors=[]
        original=hosted.atomic
        def atomic(path,value):
            if path==self.archive/hosted.IDENTITY and threading.current_thread().name=='old-mirror':
                paused.set()
                if not release.wait(5):raise AssertionError('mirror release missing')
            return original(path,value)
        def run(fn):
            try:fn()
            except Exception as error:errors.append(error)
        with mock.patch.object(hosted,'atomic',side_effect=atomic):
            old=threading.Thread(name='old-mirror',target=run,args=(lambda:hosted.mirror_hosted(self.live,self.archive),));old.start()
            self.assertTrue(paused.wait(3))
            new=threading.Thread(target=run,args=(lambda:hosted.terminal_step(self.publisher,lambda:self.payload(),self.archives),));new.start()
            deadline=time.monotonic()+3
            while hosted.read_json(self.live/hosted.TERMINAL)['state']!='published' and time.monotonic()<deadline:time.sleep(.01)
            release.set();old.join(5);new.join(5)
        self.assertFalse(old.is_alive() or new.is_alive());self.assertEqual(errors,[])
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')

class LifecycleTests(unittest.TestCase):
    run_quietly=True
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.state=self.root/'state';self.state.mkdir()
        self.archive=self.root/'archives'/'one'/'state';self.archive.mkdir(parents=True)
        self.views=copy.deepcopy(CFG)
        self.c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_log=self.root/'flow',flow_raw={'cleanup':{'archive':str(self.root/'archives')}},
            shelf=SimpleNamespace(json=lambda name:self.views if name=='.agents/delivery-views.json' else {'state':{'directory':'state'}}))
    def test_global_hosted_doctor_is_read_only_before_a_delivery_is_selected(self):
        unselected=SimpleNamespace(delivery=None,release=ROOT,shelf=self.c.shelf)
        doctor=SimpleNamespace(c=unselected,not_applicable=lambda detail:('skipped-ok',detail))
        module=flow.hosted_module(ROOT)
        before=sorted(path.relative_to(self.root) for path in self.root.rglob('*'))
        with mock.patch.object(flow,'HOSTED_TOKENS',{}), \
             mock.patch.object(module,'status',side_effect=AssertionError('unselected delivery has no status')), \
             mock.patch.object(module,'read_terminal',side_effect=AssertionError('no selected record')), \
             mock.patch.object(flow,'run',side_effect=AssertionError('diagnosis must not start a child')):
            for present in (True,False):
                with self.subTest(token_present=present),mock.patch.dict(os.environ,
                        {'FIXTURE_PUBLISH_TOKEN':TOKEN} if present else {},clear=True):
                    flow.HOSTED_TOKENS.clear()
                    verdict,detail=flow.Doctor.hosted(doctor)
                    self.assertEqual(verdict,'ok' if present else 'warn')
                    self.assertIn('configured',detail)
                    self.assertIn('no delivery selected',detail)
                    self.assertEqual('FIXTURE_PUBLISH_TOKEN is unset' in detail,not present)
                    self.assertNotIn(TOKEN,detail)
            self.views['hosted']['origin']='http://invalid.example.com'
            self.assertEqual(flow.Doctor.hosted(doctor),
                ('wrong','hosted configuration is invalid; correct .agents/delivery-views.json'))
            self.views.pop('hosted')
            self.assertEqual(flow.Doctor.hosted(doctor),('skipped-ok','hosted publishing is disabled'))
        self.assertEqual(sorted(path.relative_to(self.root) for path in self.root.rglob('*')),before)
    def test_selected_hosted_doctor_keeps_published_status_and_missing_token_warning(self):
        publisher=hosted.Publisher(self.state,self.views['hosted'],'APP-1',FakeAPI())
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1',
            **publisher.step(lambda:copy.deepcopy(VALID))})
        before={p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()}
        doctor=SimpleNamespace(c=self.c)
        # Its watcher runs: a current status reads current only while its owner does.
        with mock.patch.object(flow,'HOSTED_TOKENS',{}),mock.patch.dict(os.environ,{},clear=True), \
             mock.patch.object(flow.hosted_module(ROOT),'process_matches',return_value=True):
            verdict,detail=flow.Doctor.hosted(doctor)
        self.assertEqual(verdict,'warn')
        self.assertIn('hosted: current '+CFG['hosted']['origin']+'/d/'+publisher.identity['publicId'],detail)
        self.assertIn('FIXTURE_PUBLISH_TOKEN is unset',detail)
        self.assertEqual({p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()},before)
    def test_doctor_names_where_the_repositorys_own_guide_keeps_an_unset_token(self):
        publisher=hosted.Publisher(self.state,self.views['hosted'],'APP-1',FakeAPI())
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1',**publisher.step(lambda:copy.deepcopy(VALID))})
        doctor=SimpleNamespace(c=self.c)
        def said():
            with mock.patch.object(flow,'HOSTED_TOKENS',{}),mock.patch.dict(os.environ,{},clear=True):
                return flow.Doctor.hosted(doctor)
        # A repository with no guide of its own: the row says only to export it.
        self.assertEqual(said()[0],'warn')
        self.assertIn('FIXTURE_PUBLISH_TOKEN is unset; export it to start or retry publishing',said()[1])
        # One whose own guide keeps it: the row names the guide and its section, and the restart, never a value.
        (self.root/'docs').mkdir();(self.root/'docs/own-deliveries.md').write_text('## Hosted progress\n')
        verdict,detail=said()
        self.assertEqual(verdict,'warn')
        self.assertIn("FIXTURE_PUBLISH_TOKEN is unset; export it from where the repository's own guide keeps it "
                      "(`docs/own-deliveries.md`, Hosted progress), then restart the supervisor with lead-run --resume",detail)
        self.assertNotIn(TOKEN,detail)
    def test_binding_shelf_config_is_materialized_and_only_uploader_receives_token(self):
        applied=self.root/'.agent-skills';applied.mkdir();other=self.root/'other-generation';other.mkdir()
        (applied/'current').symlink_to(other)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}),mock.patch.object(flow,'run') as run:
            run.return_value=subprocess.CompletedProcess([],0,json.dumps({'state':'pending'}),'')
            flow.start_hosted(self.c,resume=True)
            command=run.call_args.args[0];environment=run.call_args.kwargs['env']
            self.assertIn('start',command);self.assertIn('--resume',command)
            self.assertEqual(command[command.index('--generation')+1],str(ROOT))
            self.assertEqual(command[command.index('--generation-target')+1],str(ROOT.resolve()))
            # A delivery publishes its own record folder under its key, with its archive root, as before previews.
            self.assertEqual([command[command.index(flag)+1] for flag in ('--state-dir','--key','--archive-root','--record-root')],
                             [str(self.state),'APP-1',str(flow.archive_root(self.c)),str(self.state)])
            self.assertEqual(command[command.index('--config')+1],str(self.state/'hosted-view-config.json'))
            self.assertEqual(environment['FIXTURE_PUBLISH_TOKEN'],TOKEN)
            self.assertNotIn('FIXTURE_PUBLISH_TOKEN',os.environ)
            self.assertNotIn(TOKEN,''.join(p.read_text() for p in self.state.glob('*.json')))
    def test_a_program_members_watcher_is_told_how_to_publish_its_hub_and_no_other_is(self):
        def flags(c,operation='start',**kw):
            with mock.patch.object(flow,'run') as run:
                run.return_value=subprocess.CompletedProcess([],0,json.dumps({'state':'pending'}),'')
                flow.hosted_call(c,operation,c.state,c.delivery,**kw)
            command=run.call_args.args[0]
            return {flag:command[command.index(flag)+1] for flag in ('--hub-folder','--hub-root','--hub-command') if flag in command}
        member=SimpleNamespace(**{**vars(self.c),'plan':Path('docs/plans/admin/epic-1.md'),'work':'.orchestration'})
        publish=[sys.executable,'-B','run_delivery.py','program-view','--plan',str(self.root/'docs/plans/admin/plan.md')]
        with mock.patch.object(flow,'program_plan_of',return_value='docs/plans/admin/plan.md') as program, \
                mock.patch.object(flow,'hub_home',return_value=(self.root,publish)):
            for operation in ('start','retry'):
                with self.subTest(operation=operation):
                    self.assertEqual(flags(member,operation),{'--hub-folder':str(self.root/'.orchestration/program/admin'),
                                     '--hub-root':str(self.root),'--hub-command':json.dumps(publish)})
            self.assertEqual(program.call_args.args[1],Path('docs/plans/admin/epic-1.md'))
            # The hub's own publisher and an archived record's resume publish no hub of their own.
            self.assertEqual(flags(member,program='docs/plans/admin/plan.md'),{})
            self.assertEqual(flags(self.c),{})
        with mock.patch.object(flow,'program_plan_of',return_value=None):self.assertEqual(flags(member),{})
        with mock.patch.object(flow,'program_plan_of',side_effect=OSError('unreadable')):self.assertEqual(flags(member),{})
    def test_close_budget_and_durable_request_survive_unavailable_capture_or_upload(self):
        self.assertEqual(flow.HOSTED_CLOSE_SECONDS,30)
        document={'state':{'meta':{'closing':{'started':{'entry':10},'finished':{'entry':10}}}},
                  'journal':[{'id':10,'kind':'delivery.closed'}]}
        (self.archive/'state.json').write_text(json.dumps(document['state']));(self.archive/'journal.jsonl').write_text(json.dumps(document['journal'][0])+'\n')
        with mock.patch.object(flow,'start_hosted',return_value={'state':'failed'}),mock.patch.object(flow,'hosted_info',return_value={'state':'final-publication-pending'}):
            result=flow.finalize_hosted(self.c,self.archive.parent,{'id':10},seconds=0)
        self.assertEqual(result['state'],'final-publication-pending')
        self.assertTrue((self.archive/hosted.TERMINAL).exists())
    def test_held_archive_mirror_lock_cannot_extend_close_budget(self):
        document={'state':{'meta':{'closing':{'started':{'entry':10},'finished':{'entry':10}}}},
                  'journal':[{'id':10,'kind':'delivery.closed'}]}
        (self.archive/'state.json').write_text(json.dumps(document['state']))
        (self.archive/'journal.jsonl').write_text(json.dumps(document['journal'][0])+'\n')
        ready=self.root/'lock-held'
        child=subprocess.Popen([sys.executable,'-c',
            'import fcntl,pathlib,sys,time;f=open(sys.argv[1],"a");fcntl.flock(f,fcntl.LOCK_EX);pathlib.Path(sys.argv[2]).touch();time.sleep(60)',
            str(self.archive/'hosted-mirror.lock'),str(ready)],start_new_session=True)
        def cleanup():
            if child.poll() is None:child.terminate()
            child.wait(timeout=5)
        self.addCleanup(cleanup)
        deadline=time.monotonic()+5
        while not ready.exists() and time.monotonic()<deadline:time.sleep(.02)
        self.assertTrue(ready.exists());result=[]
        with mock.patch.object(flow,'start_hosted',return_value={'state':'pending'}):
            thread=threading.Thread(target=lambda:result.append(flow.finalize_hosted(self.c,self.archive.parent,{'id':10},seconds=.2)))
            thread.start();thread.join(2);finished=not thread.is_alive()
            cleanup();thread.join(5)
        self.assertTrue(finished,'close waited for the archive mirror lock')
        self.assertEqual(result[0]['state'],'final-publication-pending')
        self.assertTrue((self.archive/hosted.TERMINAL).exists())
    def test_archive_status_needs_no_token_and_never_starts_uploader(self):
        hosted.Publisher(self.archive,self.views['hosted'],'APP-1')
        with mock.patch.dict(os.environ,{},clear=True),mock.patch.object(flow,'start_hosted') as start:
            info=flow.hosted_info(None,archive=self.archive)
        self.assertIn('url',info);start.assert_not_called()
        (self.archive/'state.json').write_text(json.dumps(render.review_state.initial_state('Archived')))
        (self.archive/'journal.jsonl').write_text('')
        info=flow.hosted_info(None,archive=self.archive)
        fake=SimpleNamespace(parse_config=lambda _:None,show=lambda _:None,
                             serve_live=lambda record,config,**kw:kw['announce']('127.0.0.1:1234'))
        with mock.patch.dict(sys.modules,{'render_state':fake}),mock.patch.dict(os.environ,{},clear=True),mock.patch.object(flow,'start_hosted') as start,contextlib.redirect_stdout(io.StringIO()) as output:
            flow.view(SimpleNamespace(archive=self.archive,port=0))
        self.assertIn(info['url'],output.getvalue());start.assert_not_called()
    def test_missing_intent_retry_refuses_an_unfinished_archive_without_changing_identity(self):
        hosted.Publisher(self.archive,self.views['hosted'],'APP-1')
        (self.archive/'state.json').write_text(json.dumps(render.review_state.initial_state('Unfinished')))
        (self.archive/'journal.jsonl').write_text('');before=(self.archive/hosted.IDENTITY).read_bytes()
        with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root):
            with self.assertRaisesRegex(flow.Stop,'no finished terminal cut'):
                flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=False))
        self.assertEqual((self.archive/hosted.IDENTITY).read_bytes(),before)
        self.assertFalse((self.archive/hosted.TERMINAL).exists())
    def test_an_archive_retry_while_its_watcher_runs_prints_the_status_and_starts_nothing(self):
        hosted.Publisher(self.archive,self.views['hosted'],'APP-1')
        # A closed archive, whose status reads a pending final whatever its watcher's own state.
        state=render.review_state.initial_state('Archived')
        state.setdefault('meta',{})['closing']={'started':{'entry':10,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':10,'at':'2026-11-15T00:00:01Z'}}
        (self.archive/'state.json').write_text(json.dumps(state))
        (self.archive/'journal.jsonl').write_text(json.dumps({'id':10,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z',
                                                             'subject':None,'lane':None,'data':{}})+'\n')
        module=flow.hosted_module(ROOT)
        for resume,state,starts in ((False,'retrying',False),(False,'failed',False),(True,'stopped',True),
                                    (True,'failed',True),(True,'retrying',False)):
            with self.subTest(resume=resume,state=state):
                hosted.atomic(self.archive/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':state,
                                                          **({} if state=='stopped' else {'code':'writer_fenced'})})
                before=(self.archive/hosted.STATUS).read_bytes()
                with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
                     mock.patch.object(module,'locked',return_value=True),mock.patch.object(module,'process_matches',return_value=True), \
                     mock.patch.object(flow,'hosted_call',return_value={'state':'pending'}) as call,mock.patch.object(flow,'HOSTED_RETRY_SECONDS',0), \
                     contextlib.redirect_stdout(io.StringIO()) as printed:
                    flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=resume))
                self.assertEqual(call.called,starts)
                if not starts:
                    self.assertEqual(json.loads(printed.getvalue())['state'],'final-publication-pending')
                    self.assertEqual((self.archive/hosted.STATUS).read_bytes(),before)
                    self.assertFalse((self.archive/hosted.TERMINAL).exists())
                (self.archive/hosted.TERMINAL).unlink(missing_ok=True)
                for notice in self.archive.glob(hosted.TERMINAL_NOTICE_PREFIX+'*.json'):notice.unlink()
    def test_start_leaves_a_running_archive_watcher_to_take_the_retry_itself(self):
        hosted.Publisher(self.archive,self.views['hosted'],'APP-1')
        hosted.atomic(self.archive/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'retrying','code':'writer_fenced'})
        inputs=SimpleNamespace(state_directory=self.archive,root=self.root,config={'hosted':self.views['hosted']})
        arguments=SimpleNamespace(operation='retry',archive_root=str(self.archive.parent.parent),resume=False,key='APP-1',
                                  generation=str(self.root),config='views.json',binding='binding.json')
        with mock.patch.object(hosted,'locked',return_value=True),mock.patch.object(hosted,'process_matches',return_value=True), \
             mock.patch.object(hosted,'stop',side_effect=AssertionError('the running watcher is left')), \
             mock.patch.object(hosted,'watcher_environment',return_value={}), \
             mock.patch.object(hosted.subprocess,'Popen',side_effect=AssertionError('nothing starts')):
            self.assertEqual(hosted.start(arguments,inputs)['state'],'retrying')
            hosted.atomic(self.archive/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'failed','code':'writer_fenced'})
            # Without --resume, a failed watcher is left too.
            self.assertEqual(hosted.start(arguments,inputs)['state'],'failed')
            with mock.patch.object(hosted,'stop',return_value=True) as stopped,self.assertRaises(AssertionError):
                hosted.start(SimpleNamespace(**{**vars(arguments),'resume':True}),inputs)
            stopped.assert_called_once_with(self.archive)
            # A live record's retry, with no archive, still replaces its running watcher, as before.
            with mock.patch.object(hosted,'stop',return_value=True) as stopped,self.assertRaises(AssertionError):
                hosted.start(SimpleNamespace(**{**vars(arguments),'archive_root':None}),inputs)
            stopped.assert_called_once_with(self.archive)
    def test_private_descriptor_transfers_token_without_environment_or_disk_copy(self):
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            descriptor=flow.hosted_credentials_pipe(self.c)
            self.assertNotIn('FIXTURE_PUBLISH_TOKEN',os.environ)
            flow.HOSTED_TOKENS.clear()
            os.environ['RUN_DELIVERY_HOSTED_FD']=str(descriptor)
            flow.receive_hosted_credentials()
            self.assertNotIn('RUN_DELIVERY_HOSTED_FD',os.environ)
            self.assertEqual(flow.HOSTED_TOKENS[('FIXTURE_PUBLISH_TOKEN',CFG['hosted']['origin'],'repo_A')],TOKEN)
        self.assertEqual(list(self.state.iterdir()),[])
    def test_a_variable_exported_empty_is_no_token_and_still_leaves_the_environment(self):
        for value,held in (('',{}),(TOKEN,{('FIXTURE_PUBLISH_TOKEN',CFG['hosted']['origin'],'repo_A'):TOKEN})):
            with self.subTest(empty=not value),mock.patch.object(flow,'HOSTED_TOKENS',{}), \
                    mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':value}):
                flow.remember_hosted(self.views)
                self.assertEqual(flow.HOSTED_TOKENS,held)
                self.assertNotIn('FIXTURE_PUBLISH_TOKEN',os.environ)
                self.assertEqual(flow.hosted_credentials_pipe(self.c) is None,not value)
    def test_a_changed_binding_takes_the_token_its_variable_holds_and_two_values_take_none(self):
        old=('FIXTURE_PUBLISH_TOKEN',CFG['hosted']['origin'],'repo_A')
        self.views['hosted']['repositoryId']='repo_B'
        member=self.views['hosted']
        with mock.patch.object(flow,'HOSTED_TOKENS',{old:TOKEN}),mock.patch.dict(os.environ,{},clear=False):
            os.environ.pop('FIXTURE_PUBLISH_TOKEN',None)
            self.assertEqual(flow.hosted_token(member),TOKEN)
            descriptor=flow.hosted_credentials_pipe(self.c)
            flow.HOSTED_TOKENS.clear()
            os.environ['RUN_DELIVERY_HOSTED_FD']=str(descriptor)
            flow.receive_hosted_credentials()
            # The restarted supervisor holds it under the binding it now reads.
            self.assertEqual(flow.HOSTED_TOKENS,{('FIXTURE_PUBLISH_TOKEN',CFG['hosted']['origin'],'repo_B'):TOKEN})
        other='b'*43
        with mock.patch.object(flow,'HOSTED_TOKENS',{old:TOKEN,('FIXTURE_PUBLISH_TOKEN','https://other.example.com','repo_C'):other}):
            self.assertIsNone(flow.hosted_token(member))
            self.assertIsNone(flow.hosted_credentials_pipe(self.c))
        # The binding's own key comes first, whatever else its variable holds.
        with mock.patch.object(flow,'HOSTED_TOKENS',{(old[0],old[1],'repo_B'):TOKEN,('FIXTURE_PUBLISH_TOKEN','https://other.example.com','repo_C'):other}):
            self.assertEqual(flow.hosted_token(member),TOKEN)
        with mock.patch.object(flow,'HOSTED_TOKENS',{('OTHER_TOKEN',CFG['hosted']['origin'],'repo_B'):TOKEN}):
            self.assertIsNone(flow.hosted_token(member))
    def test_a_base_change_restart_hands_its_child_the_token_and_never_its_environment(self):
        probe=('import hashlib,json,os,sys\n'
               'descriptor=int(os.environ["RUN_DELIVERY_HOSTED_FD"]);data=json.loads(os.read(descriptor,4097))\n'
               'print(json.dumps({"name":data["name"],"repositoryId":data["repositoryId"],'
               '"token":hashlib.sha256(data["token"].encode()).hexdigest(),"inEnvironment":"FIXTURE_PUBLISH_TOKEN" in os.environ}))')
        with mock.patch.object(flow,'HOSTED_TOKENS',{}),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            flow.remember_hosted(self.views)
            done=flow.resume_supervisor(self.c,[sys.executable,'-c',probe])
        self.assertEqual(json.loads(done.stdout),{'name':'FIXTURE_PUBLISH_TOKEN','repositoryId':'repo_A',
                         'token':hashlib.sha256(TOKEN.encode()).hexdigest(),'inEnvironment':False})
        # With no token held, or a configuration that doesn't validate, the restart runs as before, handing nothing.
        bare=[sys.executable,'-c','import os;print("RUN_DELIVERY_HOSTED_FD" in os.environ)']
        with mock.patch.object(flow,'HOSTED_TOKENS',{}),mock.patch.dict(os.environ,{},clear=False):
            os.environ.pop('FIXTURE_PUBLISH_TOKEN',None)
            self.assertEqual(flow.resume_supervisor(self.c,bare).stdout.strip(),'False')
            with mock.patch.object(flow,'hosted_settings',side_effect=flow.Stop('hosted: configuration_invalid')):
                self.assertEqual(flow.resume_supervisor(self.c,bare).stdout.strip(),'False')
    def test_both_base_change_restarts_go_through_the_hand_off(self):
        source=inspect.getsource(flow.lead_sync)+inspect.getsource(flow.switch_base)
        self.assertEqual(source.count('resume_supervisor(c, resume)'),2)
        self.assertNotIn('run(resume)',source)
    def test_invalid_optional_config_preserves_core_copy_and_valid_hosted_identity(self):
        publisher=hosted.Publisher(self.state,self.views['hosted'],'APP-1')
        (self.state/'state.json').write_text(json.dumps(render.review_state.initial_state('Local remains usable')))
        (self.state/'journal.jsonl').write_text('');(self.state/'.hosted-unreferenced').write_text('staged body')
        self.views['hosted']['origin']='http://invalid.example.com'
        latest=flow.copy_latest(self.c)/'state'
        self.assertEqual(hosted.read_json(latest/hosted.IDENTITY)['publicId'],publisher.identity['publicId'])
        self.assertFalse((latest/'.hosted-unreferenced').exists());self.assertTrue((latest/'state.json').exists())
        self.assertEqual(flow.finalize_hosted(self.c,self.archive.parent,{'id':1},seconds=0)['state'],'final-publication-pending')
        self.c.raw={'lanes':{},'stories':{}};self.c.stories={};self.c.effective_ownership=lambda _:{}
        self.c.delivery_path=self.root/'APP-1.json';self.c.work='.orchestration'
        with mock.patch.object(flow,'archive_plan_review',return_value=False),mock.patch.object(flow,'read_resources',return_value=None):
            archive,_=flow.archive_delivery(self.c)
        self.assertTrue((archive/'state/state.json').exists());self.assertFalse((archive/'state/.hosted-unreferenced').exists())
        self.assertEqual(hosted.read_json(archive/'state'/hosted.IDENTITY)['publicId'],publisher.identity['publicId'])
    def test_remote_shelf_token_is_absent_from_real_bootstrap_git_and_later_generic_children(self):
        root=self.root;real_git=shutil.which('git');wrapper=root/'bin';wrapper.mkdir();observed=root/'git-environment.jsonl'
        def git(*args):subprocess.run([real_git,'-c','maintenance.auto=false','-c','gc.auto=0',*args],cwd=root,capture_output=True,check=True)
        git('init','-q','-b','main');git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid')
        (root/'.agents').mkdir()
        (root/'.agents/orchestration.json').write_text(json.dumps({'schemaVersion':'orchestration-binding/1','base':{'remote':'origin','ref':'main'}}))
        (root/'.agents/run-delivery.json').write_text(json.dumps({'schemaVersion':'delivery-flow/1','harness':'ignore'}))
        remote=copy.deepcopy(CFG);remote['hosted']['tokenEnv']='SHELF_PUBLISH_TOKEN'
        views=root/'.agents/delivery-views.json';views.write_text(json.dumps(remote))
        git('add','.agents');git('commit','-qm','Shared shelf');git('clone','-q','--bare',str(root),str(root/'origin.git'))
        git('remote','add','origin',str(root/'origin.git'));git('fetch','-q','origin');git('checkout','-qb','feature/lane')
        views.write_text(json.dumps(CFG))
        (wrapper/'git').write_text(f'#!{sys.executable}\nimport os,sys,json,re\nwith open({str(observed)!r},"a") as out:out.write(json.dumps([sys.argv[1:],"SHELF_PUBLISH_TOKEN" in os.environ,bool(re.fullmatch("[A-Za-z0-9_-]{{43,128}}",os.environ.get("LOGNAME","")))])+"\\n")\nos.execv({real_git!r},[{real_git!r},*sys.argv[1:]])\n')
        (wrapper/'git').chmod(0o755)
        with mock.patch.dict(os.environ,{'PATH':str(wrapper)+os.pathsep+os.environ['PATH'],'SHELF_PUBLISH_TOKEN':TOKEN,'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            c=flow.Config(root,need_delivery=False,pick=False)
            self.assertEqual(c.shelf.ref,'origin/main')
            result=flow.run([sys.executable,'-c','import os;print("SHELF_PUBLISH_TOKEN" in os.environ)'],cwd=root)
            self.assertEqual(result.stdout.strip(),'False')
        git('checkout','-fq','main');remote['hosted']['tokenEnv']='LOGNAME';views.write_text(json.dumps(remote))
        git('add','.agents/delivery-views.json');git('commit','-qm','Baseline variable token');git('push','-q','origin','main')
        git('checkout','-fq','feature/lane');views.write_text(json.dumps(CFG))
        with mock.patch.dict(os.environ,{'PATH':str(wrapper)+os.pathsep+os.environ['PATH'],'LOGNAME':TOKEN,'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            c=flow.Config(root,need_delivery=False,pick=False)
            self.assertEqual(c.shelf.json('.agents/delivery-views.json')['hosted']['tokenEnv'],'LOGNAME')
        rows=[json.loads(line) for line in observed.read_text().splitlines()]
        self.assertTrue(any(argv[:1]==['fetch'] for argv,_,_ in rows))
        self.assertFalse(any(present or baseline for _,present,baseline in rows))

class OwnedProcessTests(unittest.TestCase):
    run_quietly=True
    def setUp(self):
        publisher_fixtures.ReceiverTests.setUp(self)
        self.root=self.state.resolve();(self.root/'.git').mkdir()
        self.state=self.root/'state';self.state.mkdir();self.gen=self.root/'generation';self.gen.mkdir()
        self.archives=self.root/'archives';self.archive=self.archives/'closed'/'state';self.archive.mkdir(parents=True)
        self.config=views_common.validate_config(CFG)
        self.document={'state':render.review_state.initial_state('Independent watcher'),'journal':[]}
        self.write_record(self.state)
        (self.root/'views.json').write_text(json.dumps(CFG))
        (self.root/'binding.json').write_text(json.dumps({'state':{'directory':'state'}}))
        (self.root/'sitecustomize.py').write_text(
            'import http.client,os,sys,json\nReal=http.client.HTTPConnection\n'
            f'def fixture(host,port=None,timeout=None,context=None):\n assert host=="deliveries.example.com"\n return Real("127.0.0.1",{self.server.server_port},timeout=timeout)\n'
            'http.client.HTTPSConnection=fixture\n'
            f'with open({str(self.root/"environment.jsonl")!r},"a") as out:out.write(json.dumps([sys.argv,"FIXTURE_PUBLISH_TOKEN" in os.environ])+"\\n")\n')
        clock=self.root/'watcher-clock'
        with (self.root/'sitecustomize.py').open('a') as out:
            out.write('import time,pathlib\nreal_time=time.time\n'
                f'if "watch" in sys.argv:\n def watcher_time():\n  p=pathlib.Path({str(clock)!r})\n  return real_time()+(int(p.read_text()) if p.exists() else 0)\n time.time=watcher_time\n')
        self.clock=clock
        self.environment={**os.environ,'FIXTURE_PUBLISH_TOKEN':TOKEN,'PYTHONPATH':str(self.root)}
        OWNED.add(self.state)
        self.addCleanup(OWNED.discard,self.state);self.addCleanup(hosted.stop,self.state)
        self.before={}
        for number in (signal.SIGTERM,signal.SIGHUP):
            prior=signal.getsignal(number);self.before[number]=prior
            def interrupted(signum,frame,prior=prior):
                stop_owned()
                if callable(prior):return prior(signum,frame)
                raise KeyboardInterrupt()
            signal.signal(number,interrupted)
        self.addCleanup(lambda:[signal.signal(number,prior) for number,prior in self.before.items()])
    def write_record(self,directory):
        (directory/'state.json').write_text(json.dumps(self.document['state']))
        (directory/'journal.jsonl').write_text(''.join(json.dumps(entry)+'\n' for entry in self.document['journal']))
    def command(self,operation,*extra):
        argv=[sys.executable,'-B',str(ROOT/'skills/delivery-views/scripts/hosted.py'),operation,'--config','views.json',
              '--binding','binding.json','--key','APP-1','--generation',str(self.gen),'--archive-root',str(self.archives),*extra]
        done=subprocess.run(argv,cwd=self.root,env=self.environment,capture_output=True,text=True,timeout=8,start_new_session=True)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        return json.loads(done.stdout)
    def wait_for(self,predicate,seconds=8):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.05)
        self.fail('owned watcher did not reach the expected state')
    def wait_archive_published(self):
        self.wait_for(lambda:flow.hosted_info(None,archive=self.archive).get('state')=='final-published')
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK) and not hosted.locked(self.archive/hosted.LOCK))
        info=hosted.archive_status(self.archive)
        self.assertEqual(info['state'],'final-published')
        self.assertIsNotNone(hosted.read_json(self.archive/hosted.IDENTITY)['receipt'])
        return info
    def finished(self,*,notify=True):
        self.document['journal']=[{'id':1,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}}]
        self.document['state']['meta']['closing']={'started':{'entry':1,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':1,'at':'2026-11-15T00:00:01Z'}}
        self.write_record(self.state);self.write_record(self.archive)
        if notify:return hosted.request_terminal(self.state,self.archive,self.archives,1,self.document)
    def test_two_starts_adopt_one_owner_direct_mutations_publish_and_supervisor_stop_leaves_it(self):
        # A member of a program: its passes publish the hub, whose watcher isn't running here.
        kicked=self.root/'hub-kicked';hub=self.root/'hub'
        publish=[sys.executable,'-c','import os,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(str("FIXTURE_PUBLISH_TOKEN" in os.environ))',str(kicked)]
        first=self.command('start','--hub-folder',str(hub),'--hub-root',str(self.root),'--hub-command',json.dumps(publish))
        owner=hosted.read_json(self.state/hosted.OWNER)
        second=self.command('start')
        self.assertEqual(first['url'],second['url']);self.assertEqual(hosted.read_json(self.state/hosted.OWNER)['pid'],owner['pid'])
        self.wait_for(lambda:any(op=='snapshots' for op,_,_ in self.observed))
        self.wait_for(lambda:kicked.exists() and kicked.read_text()=='True')
        self.assertTrue((hub/hosted.HUB_LOG).exists())
        self.document['state']['meta']['headline']='Direct mutation';self.write_record(self.state)
        self.wait_for(lambda:any(body and b'Direct mutation' in body for op,_,body in self.observed if op=='snapshots'))
        supervisor=flow.Supervisor.__new__(flow.Supervisor);supervisor.children={}
        supervisor.stop_children()
        self.assertTrue(hosted.process_matches(owner));self.assertTrue(hosted.locked(self.state/hosted.LOCK))
        rows=[json.loads(line) for line in (self.root/'environment.jsonl').read_text().splitlines()]
        generic=[present for argv,present in rows if 'collect' in argv]
        self.assertTrue(generic);self.assertFalse(any(generic));self.assertFalse((self.state/'tracker-ledger.json').exists())
        self.gen=self.root/'generation-two';self.gen.mkdir();self.command('start')
        replacement=hosted.read_json(self.state/hosted.OWNER)
        self.assertNotEqual(replacement['pid'],owner['pid']);self.assertFalse(hosted.process_matches(owner))
    def test_ps_children_do_not_inherit_a_bearer_valued_home_variable(self):
        views=copy.deepcopy(CFG);views['hosted']['tokenEnv']='HOME'
        (self.root/'views.json').write_text(json.dumps(views))
        wrapper=self.root/'bin';wrapper.mkdir();observed=self.root/'ps-environment.jsonl';real_ps=shutil.which('ps')
        (wrapper/'ps').write_text(f'#!{sys.executable}\nimport os,sys,re,json\nwith open({str(observed)!r},"a") as out:out.write(json.dumps(bool(re.fullmatch("[A-Za-z0-9_-]{{43,128}}",os.environ.get("HOME",""))))+"\\n")\nos.execv({real_ps!r},[{real_ps!r},*sys.argv[1:]])\n')
        (wrapper/'ps').chmod(0o755)
        self.environment.update(HOME=TOKEN,PATH=str(wrapper)+os.pathsep+self.environment['PATH'])
        self.environment.pop('FIXTURE_PUBLISH_TOKEN',None)
        self.command('start');self.wait_for(lambda:any(op=='snapshots' for op,_,_ in self.observed))
        rows=[json.loads(line) for line in observed.read_text().splitlines()]
        self.assertTrue(rows);self.assertFalse(any(rows))
        self.assertTrue(any(auth=='Bearer '+TOKEN for _,auth,_ in self.observed))
    def test_terminal_ack_archives_finished_cut_and_owner_exits_without_cleanup(self):
        self.command('start');self.finished()
        self.wait_archive_published()
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        self.assertEqual(hosted.read_json(self.archive/hosted.TERMINAL)['state'],'published')
        self.assertEqual(hosted.finished_entry(json.loads(next(body for op,_,body in reversed(self.observed) if op=='snapshots'))['document']),1)
        before=hosted.read_json(self.state/hosted.IDENTITY)['publicId']
        self.document['journal'].append({'id':2,'kind':'lane.assigned','at':'2026-11-15T00:01:00Z','subject':'APP-2','lane':'one','data':{'title':'New work'}})
        self.document['state']['meta']['headline']='Reopened delivery';self.write_record(self.state)
        self.command('start','--resume')
        self.wait_for(lambda:any(body and b'Reopened delivery' in body for op,_,body in self.observed if op=='snapshots'))
        self.assertEqual(hosted.read_json(self.state/hosted.IDENTITY)['publicId'],before)
        self.assertFalse((self.state/hosted.TERMINAL).exists());self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')
    def test_generation_flip_in_spawn_window_creates_no_obsolete_owner(self):
        target=self.gen;alias=self.root/'current';alias.symlink_to(target)
        other=self.root/'new-generation';other.mkdir();children=[]
        arguments=SimpleNamespace(config='views.json',binding='binding.json',key='APP-1',generation=str(alias),
            generation_target=str(target),archive_root=str(self.archives),resume=False)
        inputs=views_common.Inputs(self.root,self.config,{},self.state)
        popen=subprocess.Popen
        def switch(command,**kwargs):
            if 'watch' not in command:return popen(command,**kwargs)
            alias.unlink();alias.symlink_to(other)
            child=popen(command,**kwargs);children.append(child);return child
        with mock.patch.object(hosted.subprocess,'Popen',side_effect=switch):
            with self.assertRaisesRegex(hosted.PublishError,'owner_start_failed'):hosted.start(arguments,inputs)
        self.assertEqual(len(children),1);children[0].wait(timeout=5)
        self.assertFalse((self.state/hosted.IDENTITY).exists());self.assertFalse(hosted.locked(self.state/hosted.LOCK))
    def test_recreated_record_path_does_not_keep_the_previous_owner_alive(self):
        self.command('start');prior=self.root/'previous-record'
        self.state.rename(prior);self.state.mkdir();self.write_record(self.state)
        OWNED.add(prior);self.addCleanup(OWNED.discard,prior);self.addCleanup(hosted.stop,prior)
        self.wait_for(lambda:not hosted.locked(prior/hosted.LOCK))
        self.assertFalse((self.state/hosted.IDENTITY).exists())
    def test_control_contention_retains_finished_archive_and_later_retry_uses_same_identity(self):
        self.command('start');self.wait_for(lambda:hosted.read_json(self.state/hosted.IDENTITY)['receipt'] is not None)
        hosted.stop(self.state)
        identity=hosted.read_json(self.state/hosted.IDENTITY)
        self.finished(notify=False)
        hosted.mirror_hosted(self.state,self.archive)
        c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.archives)}},shelf=SimpleNamespace(json=lambda _:CFG))
        ready=self.root/'control-held'
        child=subprocess.Popen([sys.executable,'-c',
            'import fcntl,pathlib,sys,time;f=open(sys.argv[1],"a");fcntl.flock(f,fcntl.LOCK_EX);pathlib.Path(sys.argv[2]).touch();time.sleep(60)',
            str(self.state/hosted.CONTROL),str(ready)],start_new_session=True)
        def cleanup():
            if child.poll() is None:child.terminate()
            child.wait(timeout=5)
        self.addCleanup(cleanup);self.wait_for(ready.exists)
        live=flow.hosted_info(c)
        self.assertEqual(live['state'],'final-publication-pending')
        self.assertTrue(live['url'].endswith(identity['publicId']))
        self.assertEqual(live['receipt'],identity['receipt'])
        self.assertIn('final-publication-pending '+live['url'],flow.hosted_line(c))
        before=(self.archive/hosted.IDENTITY).read_bytes();began=time.monotonic()
        with mock.patch.dict(os.environ,self.environment):
            result=flow.finalize_hosted(c,self.archive.parent,{'id':1},seconds=.2)
        self.assertLess(time.monotonic()-began,2);self.assertEqual(result['state'],'final-publication-pending')
        self.assertEqual((self.archive/hosted.IDENTITY).read_bytes(),before)
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-publication-pending')
        cleanup();OWNED.add(self.archive);self.addCleanup(OWNED.discard,self.archive);self.addCleanup(hosted.stop,self.archive)
        with mock.patch.object(flow,'Config',return_value=c),mock.patch.object(flow,'repo',return_value=self.root),mock.patch.dict(os.environ,self.environment),contextlib.redirect_stdout(io.StringIO()):
            flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=False))
        self.wait_archive_published()
        accepted=hosted.read_json(self.archive/hosted.IDENTITY)
        self.assertEqual(accepted['publicId'],identity['publicId'])
        self.assertGreater(accepted['receipt']['sequence'],identity['receipt']['sequence'])
    def test_active_owner_control_contention_receives_terminal_deadline_and_allows_same_id_retry(self):
        self.command('start');self.wait_for(lambda:hosted.read_json(self.state/hosted.IDENTITY)['receipt'] is not None)
        identity=hosted.read_json(self.state/hosted.IDENTITY);owner=hosted.read_json(self.state/hosted.OWNER)
        self.api.code='unauthorized';self.finished(notify=False);hosted.mirror_hosted(self.state,self.archive)
        c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.archives)}},shelf=SimpleNamespace(json=lambda _:CFG))
        ready=self.root/'active-control-held'
        child=subprocess.Popen([sys.executable,'-c',
            'import fcntl,pathlib,sys,time;f=open(sys.argv[1],"a");fcntl.flock(f,fcntl.LOCK_EX);pathlib.Path(sys.argv[2]).touch();time.sleep(60)',
            str(self.state/hosted.CONTROL),str(ready)],start_new_session=True)
        def cleanup():
            if child.poll() is None:child.terminate()
            child.wait(timeout=5)
        self.addCleanup(cleanup);self.wait_for(ready.exists)
        before=(self.archive/hosted.IDENTITY).read_bytes();began=time.monotonic()
        with mock.patch.dict(os.environ,self.environment):result=flow.finalize_hosted(c,self.archive.parent,{'id':1},seconds=.2)
        self.assertLess(time.monotonic()-began,2);self.assertEqual(result['state'],'final-publication-pending')
        self.assertTrue(hosted.process_matches(owner));self.assertEqual((self.archive/hosted.IDENTITY).read_bytes(),before)
        intent=hosted.read_terminal(self.state,self.archives)
        self.assertIsNotNone(intent,'the existing owner must receive intent before CONTROL is free')
        self.assertLessEqual(intent['retryUntil']-intent['requestedAt'],600000)
        again=hosted.request_terminal(self.state,self.archive,self.archives,1,self.document,timeout=0)
        self.assertEqual(again['requestedAt'],intent['requestedAt'])
        self.assertEqual(again['retryUntil'],intent['retryUntil'])
        self.wait_for(lambda:hosted.read_json(self.state/hosted.STATUS).get('code')=='unauthorized')
        cleanup();self.clock.write_text('700')
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        # The watcher lets its lock go before its process is gone, and a retry refuses while the recorded owner runs.
        self.wait_for(lambda:not hosted.process_matches(owner))
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-publication-pending')
        self.assertEqual(hosted.read_json(self.archive/hosted.IDENTITY)['publicId'],identity['publicId'])
        self.clock.write_text('0');self.api.code=None
        OWNED.add(self.archive);self.addCleanup(OWNED.discard,self.archive);self.addCleanup(hosted.stop,self.archive)
        with mock.patch.object(flow,'Config',return_value=c),mock.patch.object(flow,'repo',return_value=self.root),mock.patch.dict(os.environ,self.environment),contextlib.redirect_stdout(io.StringIO()):
            flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=False))
        self.wait_archive_published()
        self.assertEqual(hosted.read_json(self.archive/hosted.IDENTITY)['publicId'],identity['publicId'])
    def test_expired_terminal_self_exit_and_separate_fixture_cleanup_proof(self):
        self.environment.pop('FIXTURE_PUBLISH_TOKEN');self.command('start')
        intent=self.finished();intent.update(requestedAt=1,retryUntil=600001);hosted.atomic(self.state/hosted.TERMINAL,intent)
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-publication-pending')
        self.environment['FIXTURE_PUBLISH_TOKEN']=TOKEN
        self.command('start','--resume')
        renewed=hosted.read_json(self.state/hosted.TERMINAL)
        self.assertGreater(renewed['retryUntil'],int(time.time()*1000))
        self.wait_archive_published()
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        # Keep the source intact: this independent cleanup path must stop the
        # owner even though neither production disappearance guard fires.
        self.document['journal'].append({'id':2,'kind':'lane.assigned','at':'2026-11-15T00:01:00Z',
                                        'subject':'APP-2','lane':'one','data':{'title':'New work'}})
        self.write_record(self.state);self.command('start')
        self.assertTrue(hosted.locked(self.state/hosted.LOCK));stop_owned()
        self.assertFalse(hosted.locked(self.state/hosted.LOCK));self.assertTrue((self.state/'state.json').exists())
    def test_terminal_deadline_cancels_hanging_collection_and_upload_processes(self):
        custom=self.root/'sitecustomize.py';original=custom.read_text()
        marker=self.root/'hanging-pid'
        # Guards against reading the hanging child's pid before it is written: the marker appears only once whole,
        # by rename, so a wait for it to exist never reads an empty or partial file.
        mark=(f'def mark():\n part={str(marker)+".part"!r}\n with open(part,"w") as out:out.write(str(os.getpid()))\n'
              f' os.replace(part,{str(marker)!r})\n')
        for operation in ('collect','snapshots'):
            with self.subTest(operation=operation):
                custom.write_text(original+
                    'import time\n'+mark+
                    ('if "collect" in sys.argv:\n mark()\n time.sleep(60)\n'
                     if operation=='collect' else
                     'request=Real.request\n'+
                     'def hanging(self,method,url,*args,**kw):\n if url.endswith("/snapshots"):\n  mark()\n  time.sleep(60)\n return request(self,method,url,*args,**kw)\nReal.request=hanging\n'))
                self.command('start');self.finished()
                self.wait_for(marker.exists)
                pid=int(marker.read_text());intent=hosted.read_json(self.state/hosted.TERMINAL)
                until=int(time.time()*1000)+500
                intent.update(requestedAt=until-600000,retryUntil=until);hosted.atomic(self.state/hosted.TERMINAL,intent)
                self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK),seconds=5)
                self.assertIsNone(hosted.process_started(pid));self.assertEqual(hosted.archive_status(self.archive)['state'],'final-publication-pending')
                marker.unlink();(self.state/hosted.TERMINAL).unlink()
    def test_close_success_delay_unavailable_are_bounded_and_lost_ack_archive_retry_keeps_identity(self):
        c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.archives)}},shelf=SimpleNamespace(json=lambda _:CFG))
        # The receiver delays actual snapshot acknowledgements, rather than replacing the close function or its
        # polling loop. Guards against a close that returns before the receipt lands: given the whole close budget, so
        # a slow machine can't use it up, the close waits on the receipt and returns well before its deadline.
        class Delayed(FakeAPI):
            def __call__(self,method,operation,body=None,headers=None):
                if operation=='snapshots':time.sleep(.3)
                return super().__call__(method,operation,body,headers)
        self.api=Delayed()
        self.finished()
        began=time.monotonic()
        with mock.patch.dict(os.environ,self.environment):
            result=flow.finalize_hosted(c,self.archive.parent,{'id':1},seconds=flow.HOSTED_CLOSE_SECONDS)
        self.assertEqual(result['state'],'final-published')
        self.assertLess(time.monotonic()-began,flow.HOSTED_CLOSE_SECONDS-5,'the close waited out its budget')
        self.assertEqual(hosted.read_json(self.state/hosted.IDENTITY)['receipt']['digest'],self.api.session_value['receipt']['digest'])
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        # Guards against a close that ignores its `seconds` budget: the receiver holds every snapshot unanswered until
        # the close has returned, so only the close's own deadline can end it.
        for path in self.state.glob('hosted-*'):
            if path.is_file():path.unlink()
        released=threading.Event();self.addCleanup(released.set)
        class Held(FakeAPI):
            def __call__(self,method,operation,body=None,headers=None):
                if operation=='snapshots':released.wait(60)
                return super().__call__(method,operation,body,headers)
        self.api=Held();self.finished()
        began=time.monotonic()
        with mock.patch.dict(os.environ,self.environment):
            result=flow.finalize_hosted(c,self.archive.parent,{'id':1},seconds=3)
        took=time.monotonic()-began;released.set()
        self.assertEqual(result['state'],'final-publication-pending')
        # Both edges: load can only lengthen the close, so the lower edge never flakes, and it fails a close that
        # gives up on the receipt before its own deadline.
        self.assertGreaterEqual(took,3-.5,'the close gave up before its own deadline')
        self.assertLess(took,3+2,'the close ran past its own deadline')
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK),seconds=20)
        # A second close with no available credential still records its intent
        # within the caller's remaining budget; its observer continues separately.
        for path in self.state.glob('hosted-*'):
            if path.is_file():path.unlink()
        self.api=FakeAPI();self.api.code='unauthorized';self.finished()
        began=time.monotonic()
        with mock.patch.dict(os.environ,self.environment):
            result=flow.finalize_hosted(c,self.archive.parent,{'id':1},seconds=.5)
        self.assertLess(time.monotonic()-began,1);self.assertEqual(result['state'],'final-publication-pending')
        stop_owned()
        for path in self.state.glob('hosted-*'):
            if path.is_file():path.unlink()
        self.api=FakeAPI();self.mode='lost';self.command('start');self.finished()
        self.wait_for(lambda:bool((hosted.read_json(self.state/hosted.IDENTITY,optional=True) or {}).get('pending')))
        stop_owned();hosted.mirror_hosted(self.state,self.archive)
        identity=hosted.read_json(self.archive/hosted.IDENTITY);pending=identity['pending']
        self.assertIsNotNone(pending)
        before=(self.archive/(hosted.PENDING_PREFIX+pending['digest']+'.json')).read_bytes()
        OWNED.add(self.archive);self.addCleanup(OWNED.discard,self.archive);self.addCleanup(hosted.stop,self.archive)
        with mock.patch.object(flow,'Config',return_value=c),mock.patch.object(flow,'repo',return_value=self.root),mock.patch.dict(os.environ,self.environment):
            with contextlib.redirect_stdout(io.StringIO()):flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=False))
        self.wait_archive_published()
        after=hosted.read_json(self.archive/hosted.IDENTITY)
        self.assertEqual(identity['publicId'],after['publicId']);self.assertEqual(after['receipt']['digest'],hashlib.sha256(before).hexdigest())
        self.assertEqual(sum(op=='snapshots' for op,_,_ in self.observed[-4:]),1)

    def test_an_archived_member_is_republished_once_through_its_archive_with_only_the_hub_link_added(self):
        """The hub's links pass against the loopback viewer: the archived member is resumed from its archive, its one
        new cut differs from its last only by view.program, the republish is recorded once accepted, and a later
        pass makes no second cut."""
        self.command('start');self.finished();self.wait_archive_published()
        self.wait_for(lambda:not hosted.locked(self.archive/hosted.LOCK))
        snapshots=lambda:[json.loads(body) for op,_,body in self.observed if op=='snapshots']
        last=snapshots()[-1]
        c=SimpleNamespace(root=self.root,main=self.root,work='.orchestration',state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.archives)}},shelf=SimpleNamespace(json=lambda _:CFG))
        plan='docs/plans/admin/plan.md';hub=flow.hub_folder(c,plan);hub.mkdir(parents=True)
        (hub/'program.json').write_text(json.dumps({'program':{'name':'Admin data layer'},
            'lines':[{'key':'APP-1','title':'One','found':{'source':'archive','path':str(self.archive)}}]}))
        hosted.Publisher(hub,self.config['hosted'],'program.admin',FakeAPI()).step(
            lambda:json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text()))
        href='https://deliveries.example.com/p/'+hosted.read_json(hub/hosted.IDENTITY)['publicId']
        OWNED.add(self.archive);self.addCleanup(OWNED.discard,self.archive);self.addCleanup(hosted.stop,self.archive)
        with mock.patch.dict(os.environ,self.environment):
            said=flow.program_links(c,plan)
        self.assertEqual(len(said),1);self.assertIn('republishing state with its hub link',said[0])
        self.wait_for(lambda:'program' in snapshots()[-1]['view'])
        self.wait_for(lambda:not hosted.locked(self.archive/hosted.LOCK))
        cut=snapshots()[-1]
        hub_part=lambda value:{key:value[key] for key in ('name','href')} if isinstance(value,dict) else value
        self.assertEqual(hub_part(cut['view']['program']),{'name':'Admin data layer','href':href})
        # The one member is where its page is, with its own hosted page, and has no neighbour.
        self.assertEqual((cut['view']['program']['previous'],cut['view']['program']['next'],
                          [(m['name'],m['current']) for m in cut['view']['program']['members']]),(None,None,[('APP-1: One',True)]))
        strip=lambda value:{**value,'sourceFingerprint':None,'view':{k:v for k,v in value['view'].items() if k!='program'}}
        self.assertEqual(strip(cut),strip(last))
        self.assertEqual(hosted.archive_status(self.archive)['state'],'final-published')
        with mock.patch.dict(os.environ,self.environment):
            self.assertEqual(flow.program_links(c,plan),['hosted hub: state links to its hub'])
            published=len(snapshots())
            self.assertEqual(flow.program_links(c,plan),[])
        self.assertEqual(hosted.read_json(self.archive/flow.HUB_REPUBLISH)['href'],href)
        time.sleep(.5);self.assertEqual(len(snapshots()),published)

    def test_a_member_closed_after_its_hub_carries_the_link_in_its_final_cut_with_no_extra_republish(self):
        """A live member takes the hub's link, publishes it, and closes through close's own archive copy (the record
        copied without its hosted sidecars, then copy_hosted): its final cut, captured from the archive, carries the
        link, and the hub's next pass records it with no resume and no further cut."""
        self.command('start')
        snapshots=lambda:[json.loads(body) for op,_,body in self.observed if op=='snapshots']
        self.wait_for(lambda:snapshots())
        c=SimpleNamespace(root=self.root,main=self.root,work='.orchestration',state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.archives)}},shelf=SimpleNamespace(json=lambda _:CFG))
        plan='docs/plans/admin/plan.md';hub=flow.hub_folder(c,plan);hub.mkdir(parents=True)
        def found(source,path):
            (hub/'program.json').write_text(json.dumps({'program':{'name':'Admin data layer'},
                'lines':[{'key':'APP-1','title':'One','found':{'source':source,'path':str(path)}}]}))
        found('record',self.state)
        hosted.Publisher(hub,self.config['hosted'],'program.admin',FakeAPI()).step(
            lambda:json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text()))
        link={'name':'Admin data layer','href':'https://deliveries.example.com/p/'+hosted.read_json(hub/hosted.IDENTITY)['publicId']}
        with mock.patch.object(flow,'hosted_call') as call:
            self.assertEqual(flow.program_links(c,plan),[])
        call.assert_not_called()
        # The live member's watcher sees the link beside its record and publishes it.
        hub_part=lambda value:{key:value[key] for key in ('name','href')} if isinstance(value,dict) else value
        self.wait_for(lambda:hub_part(snapshots()[-1]['view'].get('program'))==link)
        # Close: the record finishes, close copies it as archive_delivery does, and the terminal cut is captured there.
        self.finished(notify=False)
        shutil.rmtree(self.archive)
        shutil.copytree(self.state,self.archive,ignore=shutil.ignore_patterns('hosted-*','.hosted-*'))
        self.assertFalse((self.archive/hosted.PROGRAM_LINK).exists())
        flow.copy_hosted(c,self.archive)
        hosted.request_terminal(self.state,self.archive,self.archives,1,self.document)
        self.wait_archive_published()
        final=snapshots()[-1]
        self.assertEqual((hosted.finished_entry(final['document']),hub_part(final['view'].get('program'))),(1,link))
        published=len(snapshots())
        found('archive',self.archive)
        with mock.patch.object(flow,'hosted_call') as call:
            self.assertEqual(flow.program_links(c,plan),['hosted hub: state links to its hub'])
        call.assert_not_called()
        self.assertEqual(hosted.read_json(self.archive/flow.HUB_REPUBLISH)['href'],link['href'])
        time.sleep(.3);self.assertEqual(len(snapshots()),published)

class ProgramHubWatcherTests(unittest.TestCase):
    """The hosted watcher in its program mode: the hub's cut, from this release's run-delivery `program-cut` (here a
    stub printing cut.json), published under the program renderer and the key `program.<folder>`, adopted by a second
    start, published again when program.json or a member's record moves, confirmed while nothing does, and stopped for
    good once its Complete cut is published. A viewer without the program type refuses it."""
    run_quietly=True
    command=OwnedProcessTests.command
    write_record=OwnedProcessTests.write_record
    def wait_for(self,predicate,seconds=30):
        """As the owned-process rows wait, with room for a loaded machine: each step spawns Python children."""
        OwnedProcessTests.wait_for(self,predicate,seconds)
    def setUp(self):
        OwnedProcessTests.setUp(self)
        self.programs=True
        # The watcher's schedule runs on the monotonic clock: the clock file moves it too, here.
        with (self.root/'sitecustomize.py').open('a') as out:
            out.write('if "watch" in sys.argv:\n real_monotonic=time.monotonic\n'
                      f' def watcher_monotonic():\n  p=pathlib.Path({str(self.clock)!r})\n'
                      '  return real_monotonic()+(int(p.read_text()) if p.exists() else 0)\n time.monotonic=watcher_monotonic\n')
        self.hub=self.root/'program'/'admin';self.hub.mkdir(parents=True)
        (self.root/'hub-binding.json').write_text(json.dumps({'state':{'directory':'program/admin'}}))
        self.member=self.root/'member';self.member.mkdir();(self.member/'state.json').write_text('{}')
        (self.hub/'program.json').write_text(json.dumps({'lines':[{'found':{'source':'record','path':str(self.member)}}]}))
        script=self.gen/'skills/run-delivery/scripts';script.mkdir(parents=True)
        # It answers program-cut with cut.json, and program-links, which the watcher runs once the viewer holds a cut,
        # by recording which hub identity it found.
        (script/'run_delivery.py').write_text('import json,pathlib,sys\n'
            'if sys.argv[1:3]==["program-links","--plan"]:\n'
            ' identity=json.loads(pathlib.Path("program/admin/hosted-identity.json").read_text())\n'
            ' with open("links.jsonl","a") as out:out.write(json.dumps(identity["receipt"] is not None)+"\\n")\n'
            ' sys.stdout.write(json.dumps({"said":[]}));sys.exit(0)\n'
            'assert sys.argv[1:3]==["program-cut","--plan"]\n'
            'sys.stdout.write(pathlib.Path("cut.json").read_text())\n')
        self.cut=json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text())
        self.write_cut()
        OWNED.add(self.hub);self.addCleanup(OWNED.discard,self.hub);self.addCleanup(hosted.stop,self.hub)
    def write_cut(self,**program):
        self.cut['program'].update(program)
        self.cut['sourceFingerprint']=hashlib.sha256(json.dumps(self.cut,sort_keys=True).encode()).hexdigest()
        (self.root/'cut.json').write_text(json.dumps(self.cut))
    def start(self):
        argv=[sys.executable,'-B',str(ROOT/'skills/delivery-views/scripts/hosted.py'),'start','--config','views.json',
              '--binding','hub-binding.json','--key','program.admin','--generation',str(self.gen),
              '--record-root',str(self.hub),'--program-plan',str(self.root/'docs/plans/admin/plan.md')]
        done=subprocess.run(argv,cwd=self.root,env=self.environment,capture_output=True,text=True,timeout=8,start_new_session=True)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        return json.loads(done.stdout)
    def snapshots(self):
        return [json.loads(body) for op,_,body in self.observed if op=='snapshots']
    def test_the_hub_publishes_its_program_cut_and_a_second_start_adopts_its_watcher(self):
        first=self.start();owner=hosted.read_json(self.hub/hosted.OWNER)
        self.assertRegex(first['url'],r'^https://deliveries\.example\.com/p/[a-f0-9]{64}$')
        self.wait_for(lambda:self.snapshots())
        self.assertEqual(self.snapshots()[0]['schemaVersion'],'hosted-program-snapshot/1')
        session=next(json.loads(body) for op,_,body in self.observed if op=='session')
        self.assertEqual(session['deliveryKey'],'program.admin')
        self.assertEqual(set(self.renderers),{'program-hub/1'})
        second=self.start()
        self.assertEqual((second['url'],hosted.read_json(self.hub/hosted.OWNER)['pid']),(first['url'],owner['pid']))
        # run-delivery reads the watcher as alive while it holds its lock, and as dead once it stopped.
        release=SimpleNamespace(release=ROOT)
        self.assertTrue(flow.hub_alive(release,self.hub))
        # A member's record moving is seen without collecting: the next cut is published.
        self.write_cut(headline='3 lines closed; 2 in QA.')
        (self.member/'state.json').write_text('{"moved": true}')
        self.wait_for(lambda:self.snapshots()[-1]['program']['headline']=='3 lines closed; 2 in QA.')
        # The token reaches the watcher and its transport alone, never the collect.
        said=[json.loads(line) for line in (self.root/'environment.jsonl').read_text().splitlines()]
        self.assertTrue(all(not token for argv,token in said if 'program-cut' in argv))
        # Once the viewer holds a cut, the watcher links the members up, keeping the credential archived members'
        # resumes need.
        self.wait_for(lambda:(self.root/'links.jsonl').exists())
        self.assertTrue(all(json.loads(line) for line in (self.root/'links.jsonl').read_text().splitlines()))
        said=[json.loads(line) for line in (self.root/'environment.jsonl').read_text().splitlines()]
        self.assertTrue([token for argv,token in said if 'program-links' in argv])
        self.assertTrue(all(token for argv,token in said if 'program-links' in argv))
        hosted.stop(self.hub)
        self.wait_for(lambda:not flow.hub_alive(release,self.hub))
    def forge_fixture(self):
        """`scrubEnv` lists the forge token, its user and one other secret, and both bindings' forge snapshot passes
        the token as `--token-env NAME` and the user as `--user-env=NAME`; each child logs which of the publishing
        token, the forge token, its user and the other secret it holds."""
        views=copy.deepcopy(CFG);views['scrubEnv']=['FIXTURE_FORGE_TOKEN','FIXTURE_FORGE_USER','FIXTURE_OTHER_SECRET']
        (self.root/'views.json').write_text(json.dumps(views))
        forge={'argv':['python3','-B','snapshot.py','--kind','github','--token-env','FIXTURE_FORGE_TOKEN','--user-env=FIXTURE_FORGE_USER']}
        (self.root/'hub-binding.json').write_text(json.dumps({'state':{'directory':'program/admin','forgeSnapshot':forge}}))
        (self.root/'binding.json').write_text(json.dumps({'state':{'directory':'state','forgeSnapshot':forge}}))
        self.environment.update(FIXTURE_FORGE_TOKEN='FORGE_CANARY_'+'f'*30,FIXTURE_FORGE_USER='FORGE_USER_CANARY_'+'u'*30,
                                FIXTURE_OTHER_SECRET='OTHER_CANARY_'+'o'*30)
        with (self.root/'sitecustomize.py').open('a') as out:
            out.write(f'with open({str(self.root/"forge-environment.jsonl")!r},"a") as out:out.write(json.dumps([sys.argv,'
                      '[name in os.environ for name in ("FIXTURE_PUBLISH_TOKEN","FIXTURE_FORGE_TOKEN","FIXTURE_FORGE_USER","FIXTURE_OTHER_SECRET")]])+"\\n")\n')
    def forge_rows(self):
        log=self.root/'forge-environment.jsonl'
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    def test_a_hub_its_member_watcher_starts_keeps_the_forge_credentials_and_the_member_collect_holds_none(self):
        """After a release apply restarts a member's watcher before its hub's, the member's pass starts the hub's
        publish: the environment its kick gives that command (program-view, here a stub recording it) still holds the
        forge credentials, so the hub's watcher started with it keeps them and its `program-cut` holds them, without
        the publishing credential. The member's own collects hold neither. The fixture viewer serves one delivery, so
        the hub is started with the recorded environment once the member stops, against a fresh viewer."""
        self.forge_fixture()
        given=self.root/'kick-environment.json'
        record=[sys.executable,'-c','import json,os,sys;open(sys.argv[1],"w").write(json.dumps(dict(os.environ)))',str(given)]
        self.command('start','--hub-folder',str(self.hub),'--hub-root',str(self.root),'--hub-command',json.dumps(record))
        self.wait_for(lambda:given.exists() and given.stat().st_size>0)
        member=[present for argv,present in self.forge_rows() if 'collect' in argv and 'APP-1' in argv]
        self.assertTrue(member);self.assertTrue(all(present==[False,False,False,False] for present in member),member)
        hosted.stop(self.state);self.api=FakeAPI()
        argv=[sys.executable,'-B',str(ROOT/'skills/delivery-views/scripts/hosted.py'),'start','--config','views.json',
              '--binding','hub-binding.json','--key','program.admin','--generation',str(self.gen),
              '--record-root',str(self.hub),'--program-plan',str(self.root/'docs/plans/admin/plan.md')]
        done=subprocess.run(argv,cwd=self.root,env=json.loads(given.read_text()),capture_output=True,text=True,timeout=8,
                            start_new_session=True)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        self.wait_for(lambda:any('program-cut' in argv for argv,_ in self.forge_rows()))
        cut=[present for argv,present in self.forge_rows() if 'program-cut' in argv]
        self.assertTrue(all(present==[False,True,True,False] for present in cut),cut)
    def test_a_hub_keeps_the_forge_credentials_its_program_snapshot_reads_and_logs_what_the_cut_warns(self):
        """With `scrubEnv` listing the forge token, as this repository's own config does, the hub's watcher and its
        `program-cut` still hold the names the binding's forge snapshot passes with --token-env and --user-env, so
        forge merges reach the hub; the publishing credential and every other scrubbed name stay out of the cut.
        What the cut warns on stderr reaches hosted-hub.log."""
        self.forge_fixture()
        stub=self.gen/'skills/run-delivery/scripts/run_delivery.py'
        stub.write_text(stub.read_text().replace('sys.stdout.write(pathlib.Path("cut.json")',
            'sys.stderr.write("program-cut: the program\'s forge snapshot failed (1): bad credentials\\n")\n'
            'sys.stdout.write(pathlib.Path("cut.json")'))
        self.start()
        self.wait_for(lambda:self.snapshots())
        rows=[json.loads(line) for line in (self.root/'forge-environment.jsonl').read_text().splitlines()]
        cut=[present for argv,present in rows if 'program-cut' in argv]
        self.assertTrue(cut)
        self.assertTrue(all(present==[False,True,True,False] for present in cut),cut)
        self.assertTrue(all(present==[True,True,True,False] for argv,present in rows if 'watch' in argv))
        self.wait_for(lambda:b'forge snapshot failed (1): bad credentials' in
                      ((self.hub/hosted.HUB_LOG).read_bytes() if (self.hub/hosted.HUB_LOG).exists() else b''))
    def test_a_live_hub_whose_passes_change_nothing_confirms_each_time(self):
        self.start()
        # The watcher schedules its next confirmation once it has recorded the publish: the clock moves only after
        # that, as the viewer seeing the snapshot can come first.
        self.wait_for(lambda:(hosted.read_json(self.hub/hosted.STATUS,optional=True) or {}).get('state')=='current')
        self.clock.write_text(str(hosted.CONFIRM_SECONDS+1))
        self.wait_for(lambda:any(op=='confirm' for op,_,_ in self.observed))
        self.assertEqual(len(self.snapshots()),1)
        self.assertEqual(hosted.read_json(self.hub/hosted.STATUS)['state'],'current')
    def test_the_complete_cut_is_the_last_and_the_watcher_stops_for_good(self):
        self.write_cut(state='Complete',headline='Delivered: 4 lines on main.')
        self.start()
        self.wait_for(lambda:hosted.read_json(self.hub/hosted.STATUS,optional=True) and
                      hosted.read_json(self.hub/hosted.STATUS)['state']=='final-published')
        self.wait_for(lambda:not hosted.locked(self.hub/hosted.LOCK))
        self.assertEqual(self.snapshots()[-1]['program']['state'],'Complete')
        published=len(self.observed)
        # Started again, by any trigger: its terminal cut stands, and no watcher starts.
        again=self.start()
        self.assertEqual(again['state'],'final-published')
        time.sleep(.5)
        self.assertFalse(hosted.locked(self.hub/hosted.LOCK))
        self.assertEqual(len(self.observed),published)
    def test_a_viewer_without_the_program_type_refuses_the_hub_and_the_watcher_says_so(self):
        self.programs=False
        self.start()
        self.wait_for(lambda:(hosted.read_json(self.hub/hosted.STATUS,optional=True) or {}).get('code')=='unsupported_renderer')
        self.assertEqual(hosted.read_json(self.hub/hosted.STATUS)['state'],'failed')
        self.assertIsNone(hosted.read_json(self.hub/hosted.IDENTITY)['receipt'])


class ProgramLinkTests(unittest.TestCase):
    """Once the viewer has accepted a hub cut, run-delivery `program-links` leaves the hub's link beside each member
    record this publisher holds, and republishes each such archived member once, under the archive's own lock,
    recording it only once the viewer accepted the cut that carries the link. In-process: the archive's publisher
    talks to a FakeAPI, and the resume it would start is observed rather than run (the owned-process row runs it)."""
    PLAN='docs/plans/admin/plan.md'
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.config=views_common.validate_config(CFG);self.member=self.config['hosted']
        self.c=SimpleNamespace(root=self.root,main=self.root,work='.orchestration',release=ROOT,shelf=None)
        self.hub=flow.hub_folder(self.c,self.PLAN);self.hub.mkdir(parents=True)
        self.record=self.held('record','APP-1')
        self.archive=self.archived('archive','APP-2')
        self.unheld=self.root/'unheld';self.unheld.mkdir()
        self.lines=[('record',self.record),('archive',self.archive),('archive',self.unheld)]
        self.write_program()
        patcher=mock.patch.object(flow,'hosted_settings',return_value=(CFG,self.member));patcher.start();self.addCleanup(patcher.stop)
    def write_program(self):
        (self.hub/'program.json').write_text(json.dumps({'program':{'name':'Admin data layer'},
            'lines':[{'key':f'PH-{row}','title':path.name.title(),'found':{'source':source,'path':str(path)}}
                     for row,(source,path) in enumerate(self.lines,1)]+[{'key':None,'title':'Later','found':{'source':'none'}}]}))
    def held(self,name,key):
        folder=self.root/name;folder.mkdir()
        hosted.Publisher(folder,self.member,key,FakeAPI()).step(lambda:copy.deepcopy(VALID))
        return folder
    def document(self,title):
        document={'state':render.review_state.initial_state(title),'journal':[]}
        document['journal']=[{'id':10,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}}]
        document['state'].setdefault('meta',{})['closing']={'started':{'entry':10,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':10,'at':'2026-11-15T00:00:01Z'}}
        return document
    def archived(self,name,key,program=None):
        """An archived member whose terminal cut the viewer accepted, carrying `program` as its view.program or not."""
        folder=self.root/name;folder.mkdir();document=self.document(name)
        (folder/'state.json').write_text(json.dumps(document['state']))
        (folder/'journal.jsonl').write_text(json.dumps(document['journal'][0])+'\n')
        self.apis=getattr(self,'apis',{});self.apis[folder]=FakeAPI()
        hosted.request_terminal(folder,folder,folder,10,document)
        self.finish(folder,key,program)
        return folder
    def finish(self,folder,key,program=None):
        """What the resumed archive watcher does: capture the record's cut, with the link when given, and publish it."""
        publisher=hosted.Publisher(folder,self.member,key,self.apis[folder])
        document=hosted.record_document(folder)
        return hosted.terminal_step(publisher,lambda:hosted.public.project(document,{},self.config,
            source_fingerprint=('e' if program else 'f')*64,program=program),folder)
    def publish_hub(self):
        hosted.Publisher(self.hub,self.member,'program.admin',FakeAPI()).step(
            lambda:json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text()))
        identity=hosted.read_json(self.hub/hosted.IDENTITY)
        return {'name':'Admin data layer','href':'https://deliveries.example.com/p/'+identity['publicId']}
    def links(self):
        with mock.patch.object(flow,'hosted_call',return_value={'state':'pending'}) as call:
            said=flow.program_links(self.c,self.PLAN)
        return said,call
    def snapshots(self,folder):
        return [json.loads(body) for _,op,body,_ in self.apis[folder].calls if op=='snapshots']
    def test_no_link_is_left_before_the_viewer_accepted_a_hub_cut(self):
        hosted.Publisher(self.hub,self.member,'program.admin',FakeAPI())
        said,call=self.links()
        self.assertEqual(said,[]);call.assert_not_called()
        self.assertEqual([path for _,path in self.lines if (path/hosted.PROGRAM_LINK).exists()],[])
    def test_held_members_take_the_link_and_a_member_whose_identity_isnt_held_gets_none_and_no_resume(self):
        link=self.publish_hub()
        said,call=self.links()
        for folder in (self.record,self.archive):
            taken=hosted.program_link(folder,self.member)
            self.assertEqual({key:taken[key] for key in ('name','href')},link)
        self.assertFalse((self.unheld/hosted.PROGRAM_LINK).exists())
        # Only the held archived member is resumed: never the one this publisher holds no identity for.
        self.assertEqual([c.args[1:3] for c in call.call_args_list],[('retry',self.archive)])
        self.assertEqual(call.call_args.args[3],'APP-2');self.assertTrue(call.call_args.kwargs['resume'])
        self.assertEqual(said,['hosted hub: republishing archive with its hub link (pending)'])
        # A link already in place is left as it is, so a member's watcher sees nothing move.
        before=(self.record/hosted.PROGRAM_LINK).stat().st_mtime_ns
        self.links()
        self.assertEqual((self.record/hosted.PROGRAM_LINK).stat().st_mtime_ns,before)
    def test_each_held_member_takes_its_neighbours_and_the_members_each_linked_only_where_held(self):
        """The link a member takes names its neighbours in the program's table and every member, for its crumb and Go
        to: a member's hosted page only where this publisher holds that member's identity, else its name alone."""
        link=self.publish_hub()
        self.links()
        page=lambda folder:'https://deliveries.example.com/d/'+hosted.read_json(folder/hosted.IDENTITY)['publicId']
        record,archive=hosted.program_link(self.record,self.member),hosted.program_link(self.archive,self.member)
        # A title-only row is named by its title alone.
        members=[{'name':'PH-1: Record','href':page(self.record)},{'name':'PH-2: Archive','href':page(self.archive)},
                 {'name':'PH-3: Unheld','href':None},{'name':'Later','href':None}]
        self.assertEqual(record,{**link,'previous':None,'next':members[1],
                                 'members':[{**member,'current':index==0} for index,member in enumerate(members)]})
        self.assertEqual((archive['previous'],archive['next']),(members[0],members[2]))
        self.assertEqual([member['current'] for member in archive['members']],[False,True,False,False])
        # A neighbour whose identity this publisher comes to hold is linked on the next pass, and only then.
        before=(self.record/hosted.PROGRAM_LINK).stat().st_mtime_ns
        self.links()
        self.assertEqual((self.record/hosted.PROGRAM_LINK).stat().st_mtime_ns,before)
        hosted.Publisher(self.unheld,self.member,'APP-3',FakeAPI()).step(lambda:copy.deepcopy(VALID))
        self.links()
        self.assertEqual(hosted.program_link(self.archive,self.member)['next'],{'name':'PH-3: Unheld','href':page(self.unheld)})
        self.assertEqual(hosted.program_link(self.record,self.member)['members'][2]['href'],page(self.unheld))
        # The member collects them as its view.program.
        self.assertEqual(hosted.public.project(hosted.record_document(self.archive),{},self.config,source_fingerprint='f'*64,
                         program=hosted.program_link(self.archive,self.member))['view']['program']['previous'],members[0])

    def test_an_archived_member_is_republished_once_with_only_the_link_added_and_recorded_after_acceptance(self):
        link=self.publish_hub()
        first=self.snapshots(self.archive)[-1]
        said,call=self.links()
        call.assert_called_once()
        # The resume captures afresh: the intent no longer names the old cut, and nothing is recorded yet.
        intent=hosted.read_json(self.archive/hosted.TERMINAL)
        self.assertEqual((intent['state'],intent['digest']),('capture-pending',None))
        self.assertFalse((self.archive/flow.HUB_REPUBLISH).exists())
        # The resumed watcher publishes the record's cut, which now reads the link beside it.
        self.assertEqual(self.finish(self.archive,'APP-2',hosted.program_link(self.archive,self.member))['state'],'final-published')
        cut=self.snapshots(self.archive)[-1]
        self.assertEqual({key:cut['view']['program'][key] for key in ('name','href')},link)
        strip=lambda value:{**value,'sourceFingerprint':None,'view':{k:v for k,v in value['view'].items() if k!='program'}}
        self.assertEqual(strip(cut),strip(first))
        said,call=self.links()
        call.assert_not_called();self.assertEqual(said,['hosted hub: archive links to its hub'])
        marker=hosted.read_json(self.archive/flow.HUB_REPUBLISH)
        self.assertEqual((marker['href'],marker['digest']),(link['href'],hosted.read_json(self.archive/hosted.TERMINAL)['digest']))
        # Publishing the hub again makes no second cut.
        published=len(self.snapshots(self.archive))
        said,call=self.links()
        self.assertEqual(said,[]);call.assert_not_called();self.assertEqual(len(self.snapshots(self.archive)),published)
    def test_an_archived_members_one_republish_holds_when_a_neighbour_later_gains_a_page(self):
        """One republish per hub link, whatever a neighbour later becomes: the archive's crumb beside the record
        names the new page, but its hosted page isn't cut again; the hub, which is current, covers that neighbour."""
        self.lines[2]=('record',self.unheld);self.write_program()  # a live neighbour, not yet published
        hub=hosted.Publisher(self.hub,self.member,'program.admin',FakeAPI())
        cut=lambda fingerprint:{**json.loads((ROOT/'tests/fixtures/delivery-views/hosted/program/valid-releasing.json').read_text()),
                                'sourceFingerprint':fingerprint*64}
        hub.step(lambda:cut('c'))
        link=flow.hub_link(self.c,self.PLAN,hosted,self.member)
        self.links()
        self.finish(self.archive,'APP-2',hosted.program_link(self.archive,self.member))
        said,call=self.links()
        self.assertEqual(said,['hosted hub: archive links to its hub'])
        marker=(self.archive/flow.HUB_REPUBLISH).read_bytes()
        published=len(self.snapshots(self.archive))
        self.assertEqual(hosted.program_link(self.archive,self.member)['next'],{'name':'PH-3: Unheld','href':None})
        # The archive's next neighbour gains a hosted page; the hub's next cut, which carries it, is accepted with a
        # new receipt; and the hub's pass runs again.
        hosted.Publisher(self.unheld,self.member,'APP-3',FakeAPI()).step(lambda:copy.deepcopy(VALID))
        hub.step(lambda:cut('d'))
        self.assertNotEqual(flow.hub_link(self.c,self.PLAN,hosted,self.member)['receipt'],link['receipt'])
        said,call=self.links()
        self.assertEqual(said,[]);call.assert_not_called()
        self.assertEqual((self.archive/flow.HUB_REPUBLISH).read_bytes(),marker)
        self.assertEqual(len(self.snapshots(self.archive)),published)
        self.assertEqual(hosted.program_link(self.archive,self.member)['href'],link['href'])
        self.assertEqual(hosted.program_link(self.archive,self.member)['next']['href'],
                         'https://deliveries.example.com/d/'+hosted.read_json(self.unheld/hosted.IDENTITY)['publicId'])
    def test_the_hubs_pass_retries_its_archived_members_pending_final_and_leaves_a_published_one(self):
        link=self.publish_hub();self.links();self.finish(self.archive,'APP-2',hosted.program_link(self.archive,self.member))
        said,call=self.links()
        self.assertEqual(said,['hosted hub: archive links to its hub'])
        # The member's final cut went pending again, with no watcher: the hub's next pass retries it, resumed.
        intent=hosted.read_json(self.archive/hosted.TERMINAL);intent.update(state='final-publication-pending',digest=None,sourceFingerprint=None)
        hosted.atomic(self.archive/hosted.TERMINAL,intent)
        said,call=self.links()
        self.assertEqual(said,["hosted hub: retrying archive's pending final cut (pending)"])
        self.assertEqual((call.call_args.args[1],call.call_args.args[2],call.call_args.kwargs['resume']),('retry',self.archive,True))
        # While its watcher runs, the pass leaves it.
        with mock.patch.object(flow.hosted_module(ROOT),'locked',return_value=True):
            said,call=self.links()
        self.assertEqual(said,[]);call.assert_not_called()
    def test_a_republish_that_failed_records_nothing_and_the_next_pass_starts_it_again(self):
        self.publish_hub()
        self.links()
        # The viewer refused the cut (or was down): the archive still holds its old accepted cut.
        self.apis[self.archive].code='unavailable'
        with self.assertRaises(hosted.PublishError):self.finish(self.archive,'APP-2',hosted.program_link(self.archive,self.member))
        said,call=self.links()
        call.assert_called_once();self.assertFalse((self.archive/flow.HUB_REPUBLISH).exists())
        self.apis[self.archive].code=None
        self.finish(self.archive,'APP-2',hosted.program_link(self.archive,self.member))
        said,call=self.links()
        call.assert_not_called();self.assertTrue((self.archive/flow.HUB_REPUBLISH).exists())
    def test_a_republish_in_flight_is_left_to_finish(self):
        self.publish_hub()
        with mock.patch.object(flow.hosted_module(ROOT),'locked',return_value=True), \
                mock.patch.object(flow.hosted_module(ROOT),'process_matches',return_value=True):
            said,call=self.links()
        self.assertEqual(said,[]);call.assert_not_called()
    def test_two_publishers_reaching_an_archived_member_at_once_resume_it_once(self):
        link=self.publish_hub()
        module=flow.hosted_module(ROOT);outcomes=[]
        def resumed(*args,**kw):
            # The first resume holds the archive's republish lock until its cut is accepted.
            time.sleep(.2)
            self.finish(self.archive,'APP-2',module.program_link(self.archive,self.member))
            return {'state':'final-published'}
        with mock.patch.object(flow,'hosted_call',side_effect=resumed) as call:
            threads=[threading.Thread(target=lambda:outcomes.append(flow.republish_archived(self.c,self.archive,
                     {**link,'spec':'hosted-program-link/1','origin':self.member['origin'],'repositoryId':self.member['repositoryId'],
                      'receipt':hosted.read_json(self.hub/hosted.IDENTITY)['receipt']},module))) for _ in range(2)]
            (self.archive/hosted.PROGRAM_LINK).write_text(json.dumps({'spec':'hosted-program-link/1','origin':self.member['origin'],
                'repositoryId':self.member['repositoryId'],**link,'receipt':hosted.read_json(self.hub/hosted.IDENTITY)['receipt']}))
            for thread in threads:thread.start()
            for thread in threads:thread.join(10)
        self.assertEqual(call.call_count,1)
        # Whichever took the lock first resumed it; the other waited on the lock and found the cut accepted: it
        # records the republish, and makes no cut. Threads may finish in either order.
        self.assertEqual(collections.Counter(outcomes),collections.Counter([
            'hosted hub: republishing archive with its hub link (final-published)','hosted hub: archive links to its hub']))
        self.assertTrue((self.archive/flow.HUB_REPUBLISH).exists())


class CardStepTests(unittest.TestCase):
    """The supervisor's `card` step pushes the delivery's card when its page or phase moved since the last one written,
    and nothing else. In-process, with the card and its push stood in for."""
    PREVIEW='https://deliveries.example.com/d/'+'c'*64
    PAGE='https://deliveries.example.com/d/'+'d'*64
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.c=SimpleNamespace(delivery='PH-1',plan=Path('docs/plans/hub/PH-1.md'),flow_log=Path(temporary.name))
        self.kept=self.c.flow_log/'PH-1.card.json'
        self.kept.write_text(json.dumps({'key':'PH-1','phase':'running','page':self.PREVIEW}))
        self.pushed=[]
        def push(c,card,kept):
            self.pushed.append(dict(card));kept.write_text(json.dumps(card));return f"member card: {card['phase']}"
        for name,value in (('cards_wanted',lambda c,plan:True),('publish_card',push)):
            patcher=mock.patch.object(flow,name,value);patcher.start();self.addCleanup(patcher.stop)
    def step(self,phase,page):
        with mock.patch.object(flow,'member_card',return_value={'key':'PH-1','program':None,'phase':phase,'page':page,'at':'2026-12-03T12:00:00Z'}):
            return flow.card_step(self.c)
    def test_it_pushes_a_card_only_when_its_page_or_phase_moved(self):
        self.assertEqual(self.step('running',self.PAGE),'member card: running')
        self.assertEqual([(card['phase'],card['page']) for card in self.pushed],[('running',self.PAGE)])
        self.assertEqual(self.step('running',self.PAGE),'card unchanged')
        self.assertEqual(len(self.pushed),1)
        self.assertEqual(self.step('closed',self.PAGE),'member card: closed')
        self.assertEqual([card['phase'] for card in self.pushed],['running','closed'])
    def test_lead_init_and_lead_close_push_the_card_before_the_hub_is_kicked(self):
        order=[]
        for command in ('lead-init','lead-close'):
            with self.subTest(command=command), mock.patch.object(flow,'cfg',return_value=self.c), \
                    mock.patch.object(flow,'member_card',return_value={'key':'PH-1','phase':'running','page':self.PAGE}), \
                    mock.patch.object(flow,'kick_hub',side_effect=lambda c,plan:order.append('hub')), \
                    mock.patch.object(flow,'hubs_registered',return_value=False), mock.patch('sys.stdout',io.StringIO()):
                self.kept.unlink(missing_ok=True)
                order.clear()
                flow.hub_after(SimpleNamespace(command=command))
                self.assertEqual([card['page'] for card in self.pushed][-1:],[self.PAGE])
                self.assertEqual(order,['hub'])
        self.assertEqual(len(self.pushed),2)
    def test_a_delivery_no_program_reads_pushes_no_card(self):
        with mock.patch.object(flow,'cards_wanted',lambda c,plan:False):
            self.assertEqual(self.step('running',self.PAGE),"no program reads this delivery's card")
        # A configuration naming no plan, as a supervisor pass may hold, pushes none and never fails the pass.
        del self.c.plan
        self.assertEqual(self.step('running',self.PAGE),"no program reads this delivery's card")
        self.assertEqual(self.pushed,[])


class HubTriggerTests(unittest.TestCase):
    """run-delivery's side of the hosted hub: which program a plan belongs to, which members' hosted pages it links,
    the workflow commands that publish it in the background, and the restart any command makes of a dead watcher."""
    MEMBER = {'origin': 'https://deliveries.example.com', 'repositoryId': 'repo_A', 'tokenEnv': 'FIXTURE_PUBLISH_TOKEN'}
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        quieten(self.root)
        plans=self.root/'docs/plans/admin';plans.mkdir(parents=True)
        (plans/'plan.md').write_text('# Admin data layer - Plan\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n'
                                     '| 1 | [PH-1](epic-1.md): One | a | none |\n| 2 | [PH-2](epic-2.md): Two | b | 1 |\n')
        for name in ('epic-1.md','epic-2.md','loose.md'):(plans/name).write_text('# A plan\n')
        self.c=SimpleNamespace(root=self.root,main=self.root,work='.orchestration',release=ROOT)
    def test_a_plan_belongs_to_the_one_program_plan_in_its_folder_that_names_it(self):
        self.assertEqual(flow.program_plan_of(self.c,'docs/plans/admin/plan.md'),'docs/plans/admin/plan.md')
        self.assertEqual(flow.program_plan_of(self.c,self.root/'docs/plans/admin/epic-2.md'),'docs/plans/admin/plan.md')
        self.assertIsNone(flow.program_plan_of(self.c,'docs/plans/admin/loose.md'))
        # Named by two program plans, it belongs to neither.
        (self.root/'docs/plans/admin/other.md').write_text((self.root/'docs/plans/admin/plan.md').read_text())
        self.assertIsNone(flow.program_plan_of(self.c,'docs/plans/admin/epic-1.md'))
    def test_a_members_hosted_page_is_linked_only_when_this_publisher_holds_its_identity(self):
        folder=self.root/'record';folder.mkdir()
        identity={'spec':'hosted-delivery-identity/1','origin':self.MEMBER['origin'],'repositoryId':'repo_A',
                  'publicId':'a'*64,'receipt':{'sequence':1}}
        found={'source':'record','path':str(folder)}
        self.assertIsNone(flow.member_hosted_page(found,self.MEMBER))
        for change,linked in (({},True),({'origin':'https://elsewhere.example.com'},False),({'repositoryId':'repo_B'},False),
                              ({'receipt':None},False),({'publicId':'nothex'},False),({'spec':'other/1'},False)):
            with self.subTest(change=change):
                (folder/'hosted-identity.json').write_text(json.dumps({**identity,**change}))
                self.assertEqual(flow.member_hosted_page(found,self.MEMBER),
                                 'https://deliveries.example.com/d/'+'a'*64 if linked else None)
        self.assertIsNone(flow.member_hosted_page({'source':'preview','path':str(folder)},self.MEMBER))
        archived={'source':'archive','path':str(folder)}
        (folder/'hosted-identity.json').write_text(json.dumps(identity))
        self.assertEqual(flow.member_hosted_page(archived,self.MEMBER),'https://deliveries.example.com/d/'+'a'*64)
    def test_a_member_plans_command_publishes_its_programs_hub_in_the_background_with_the_token(self):
        started=[]
        flow.HOSTED_TOKENS[('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A')]=TOKEN
        self.addCleanup(flow.HOSTED_TOKENS.pop,('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A'),None)
        with mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=starts_into(started)):
            said=flow.kick_hub(self.c,'docs/plans/admin/epic-1.md')
            self.assertIsNone(flow.kick_hub(self.c,'docs/plans/admin/loose.md'))
        log=flow.hub_folder(self.c,'docs/plans/admin/plan.md')/flow.HUB_LOG
        self.assertEqual(said,f"hosted hub: publishing docs/plans/admin/plan.md's hub; its output goes to {log}")
        (argv,kw),=started
        self.assertEqual(argv[-3:],['program-view','--plan',str(self.root/'docs/plans/admin/plan.md')])
        self.assertEqual((kw['env']['FIXTURE_PUBLISH_TOKEN'],kw['start_new_session'],kw['cwd']),(TOKEN,True,self.root))
        # What the background program-view says goes to the hub's log, its errors with it, not nowhere.
        self.assertEqual((kw['stdout'].name,kw['stderr']),(str(log),flow.subprocess.STDOUT))
        self.assertTrue(log.is_file())
        # A hosted configuration that is invalid, or a plan that cannot be read, is said as not published.
        for raised in (flow.Stop('hosted: configuration_invalid'),PermissionError('plans unreadable')):
            with self.subTest(raised=type(raised).__name__), mock.patch.object(flow,'hosted_settings',side_effect=raised), \
                    mock.patch.object(flow.subprocess,'Popen') as popen:
                self.assertEqual(flow.kick_hub(self.c,'docs/plans/admin/epic-1.md'),
                                 f'hosted hub: not published: {type(raised).__name__}: {raised}')
                # A plan in no program has no hub: it says nothing, whatever the configuration.
                self.assertIsNone(flow.kick_hub(self.c,'docs/plans/admin/loose.md'))
            popen.assert_not_called()
        with mock.patch.object(flow,'program_plan_of',side_effect=PermissionError('plans unreadable')):
            self.assertEqual(flow.kick_hub(self.c,'docs/plans/admin/epic-1.md'),'hosted hub: not published: PermissionError: plans unreadable')
        # With no hosted view, or without the publishing credential, held or in the environment, nothing can publish:
        # the hub is rebuilt here alone, by one program-view with no publishing token, and a plan in no program has
        # none to rebuild.
        local=f"program hub: rebuilding docs/plans/admin/plan.md's hub here; its output goes to {log}"
        started.clear()
        with mock.patch.object(flow,'hosted_settings',return_value=None), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=starts_into(started)):
            self.assertEqual(flow.kick_hub(self.c,'docs/plans/admin/epic-1.md'),local)
            self.assertIsNone(flow.kick_hub(self.c,'docs/plans/admin/loose.md'))
        flow.HOSTED_TOKENS.pop(('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A'),None)
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':''},clear=False), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=starts_into(started)):
            self.assertEqual(flow.kick_hub(self.c,'docs/plans/admin/epic-1.md'),local)
        self.assertEqual(len(started),2)
        for argv,kw in started:
            self.assertEqual(argv[-3:],['program-view','--plan',str(self.root/'docs/plans/admin/plan.md')])
            self.assertNotIn('FIXTURE_PUBLISH_TOKEN',kw['env'])
    def registered(self,state,status=None,alive=False):
        registry=self.root/'.git/agent-skills/programs';registry.mkdir(parents=True,exist_ok=True)
        hub=self.root/'.orchestration/program/admin';hub.mkdir(parents=True,exist_ok=True)
        (hub/'program.json').write_text('{}')
        if status:(hub/'hosted-status.json').write_text(json.dumps({'state':status}))
        (registry/'admin.json').write_text(json.dumps({'plan':'docs/plans/admin/plan.md','root':str(self.root),
                                                      'folder':str(hub),'key':'program.admin','state':state}))
        return registry/'admin.json'
    def test_any_command_restarts_a_dead_hub_unless_its_program_is_complete(self):
        flow.CFG=None
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'):
            entry=self.registered('publishing')
            with mock.patch.object(flow,'hub_alive',return_value=False),mock.patch.object(flow,'kick_hub',return_value="hosted hub: publishing docs/plans/admin/plan.md's hub") as kick:
                self.assertEqual(flow.restart_hubs(self.c),["hosted hub: restarted the watcher of docs/plans/admin/plan.md's hub"])
            kick.assert_called_once_with(self.c,'docs/plans/admin/plan.md')
            with mock.patch.object(flow,'hub_alive',return_value=True),mock.patch.object(flow,'kick_hub') as kick:
                self.assertEqual(flow.restart_hubs(self.c),[])
            kick.assert_not_called()
            # A watcher that published the Complete cut stopped by design: never restarted, and its entry says so.
            self.registered('publishing',status='final-published')
            with mock.patch.object(flow,'hub_alive',return_value=False),mock.patch.object(flow,'kick_hub') as kick:
                self.assertEqual(flow.restart_hubs(self.c),[])
            kick.assert_not_called()
            self.assertEqual(json.loads(entry.read_text())['state'],'complete')
            with mock.patch.object(flow,'hub_alive',return_value=False),mock.patch.object(flow,'kick_hub') as kick:
                self.assertEqual(flow.restart_hubs(self.c),[])
            kick.assert_not_called()
    def test_a_dead_hub_restarts_from_any_checkout_holding_its_plan_and_from_the_main_checkout_first(self):
        """The registry names the checkout that last published the hub; a command in another checkout restarts it
        from its own copy of the plan, unmocked, and publishes from the main checkout when that holds the plan and the
        installed generation, so the hub never lives in a lead worktree a close removes."""
        other=Path(tempfile.mkdtemp()).resolve();self.addCleanup(shutil.rmtree,other,ignore_errors=True)
        subprocess.run(['git','init','-q',str(other)],check=True)
        quieten(other)
        (other/'docs/plans/admin').mkdir(parents=True)
        for name in ('plan.md','epic-1.md'):(other/'docs/plans/admin'/name).write_text((self.root/'docs/plans/admin'/name).read_text())
        entry=self.registered('publishing');data=json.loads(entry.read_text());data['root']=str(other);entry.write_text(json.dumps(data))
        flow.HOSTED_TOKENS[('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A')]=TOKEN
        self.addCleanup(flow.HOSTED_TOKENS.pop,('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A'),None)
        started=[]
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)),mock.patch.object(flow,'hub_alive',return_value=False), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=starts_into(started)):
            said=flow.restart_hubs(self.c)
            # The registered checkout gone, this one's copy is read all the same.
            shutil.rmtree(other)
            again=flow.restart_hubs(self.c)
        log=flow.hub_folder(self.c,'docs/plans/admin/plan.md')/flow.HUB_LOG
        self.assertEqual(said,[f"hosted hub: restarted the watcher of docs/plans/admin/plan.md's hub; its output goes to {log}"])
        self.assertEqual(len(again),1)
        self.assertEqual([(argv[-1],kw['cwd']) for argv,kw in started],[(str(self.root/'docs/plans/admin/plan.md'),self.root)]*2)
        # A checkout without the plan restarts it from the registered one's.
        subprocess.run(['git','init','-q',str(other)],check=True)
        quieten(other)
        (other/'docs/plans/admin').mkdir(parents=True)
        for name in ('plan.md','epic-1.md'):(other/'docs/plans/admin'/name).write_text((self.root/'docs/plans/admin'/name).read_text())
        (self.root/'docs/plans/admin/plan.md').unlink();started.clear()
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)),mock.patch.object(flow,'hub_alive',return_value=False), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=starts_into(started)):
            self.assertEqual(len(flow.restart_hubs(self.c)),1)
        self.assertEqual([(argv[-1],kw['cwd']) for argv,kw in started],[(str(other/'docs/plans/admin/plan.md'),other)])
        # A main checkout holding the plan and the generation is where the hub publishes from.
        main=Path(tempfile.mkdtemp()).resolve();self.addCleanup(shutil.rmtree,main,ignore_errors=True)
        (main/'docs/plans/admin').mkdir(parents=True);(main/'docs/plans/admin/plan.md').write_text('x')
        script=main/'.agent-skills/current/skills/run-delivery/scripts';script.mkdir(parents=True);(script/'run_delivery.py').write_text('')
        home,command=flow.hub_home(SimpleNamespace(root=self.root,main=main,release=ROOT),'docs/plans/admin/plan.md')
        self.assertEqual((home,command[2],command[-1]),(main,str(script/'run_delivery.py'),str(main/'docs/plans/admin/plan.md')))
        home,command=flow.hub_home(self.c,'docs/plans/admin/plan.md')
        self.assertEqual((home,command[-1]),(self.root,str(self.root/'docs/plans/admin/plan.md')))
    def test_a_lead_checkout_a_live_hub_publishes_from_is_kept_at_close(self):
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'):
            entry=self.registered('publishing')
            self.assertEqual(flow.hub_rooted_in(self.c,self.root),'docs/plans/admin/plan.md')
            self.assertIsNone(flow.hub_rooted_in(self.c,self.root/'elsewhere'))
            data=json.loads(entry.read_text());data['state']='complete';entry.write_text(json.dumps(data))
            self.assertIsNone(flow.hub_rooted_in(self.c,self.root))
        # Driven: a close whose archive holds everything keeps the lead checkout while a hub publishes from it.
        lead=self.root/'lead';lead.mkdir()
        archive=self.root/'archive';(archive/'state').mkdir(parents=True)
        (archive/'state/journal.jsonl').write_text(json.dumps({'id':1})+'\n')
        member=SimpleNamespace(delivery='PH-1',main=self.root/'main',state=self.root/'state',lane_checkout=lambda key:lead)
        with mock.patch.object(flow,'load_state',return_value={'journal':[{'id':1}]}), \
                mock.patch.object(flow,'kept_close',return_value={'archive':str(archive)}),mock.patch.object(flow,'latest_close'), \
                mock.patch.object(flow,'delivery_processes',return_value=[]),mock.patch.object(flow,'owned_hosted_processes',return_value=set()), \
                mock.patch.object(flow,'hub_rooted_in',return_value='docs/plans/admin/plan.md'), \
                mock.patch.object(flow,'git',side_effect=AssertionError('nothing is removed')):
            self.assertEqual(flow.retire_lead(member),([],[f'{lead} kept: the program hub docs/plans/admin/plan.md publishes from it until its program is Complete']))
    def test_publish_hub_starts_or_adopts_the_watcher_registers_it_and_says_the_link_and_who_can_open(self):
        url='https://deliveries.example.com/p/'+'d'*64
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow,'hosted_call',return_value={'state':'current','url':url}) as call:
            said=flow.publish_hub(self.c,'docs/plans/admin/plan.md',{})
        call.assert_called_once_with(self.c,'start',self.root/'.orchestration/program/admin','program.admin',archive=False,
                                     program='docs/plans/admin/plan.md')
        self.assertEqual(said,[f'hosted hub: {url}','anyone with the hub\'s link can open the hosted page of every member it links to'])
        entry=json.loads((self.root/'.git/agent-skills/programs/admin.json').read_text())
        self.assertEqual((entry['key'],entry['state'],entry['root']),('program.admin','publishing',str(self.root)))
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow,'hosted_call',return_value={'state':'final-published','url':url}):
            flow.publish_hub(self.c,'docs/plans/admin/plan.md',{})
        self.assertEqual(json.loads((self.root/'.git/agent-skills/programs/admin.json').read_text())['state'],'complete')
        # A later call from another checkout that adopts the live watcher leaves the registry naming the watcher's own.
        other=SimpleNamespace(root=self.root/'elsewhere',main=self.root,work='.orchestration',release=ROOT)
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)),mock.patch.object(flow,'hub_alive',return_value=True), \
                mock.patch.object(flow,'hosted_call',return_value={'state':'current','url':url}):
            flow.publish_hub(other,'docs/plans/admin/plan.md',{})
        self.assertEqual(json.loads((self.root/'.git/agent-skills/programs/admin.json').read_text())['root'],str(self.root))
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'), \
                mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)),mock.patch.object(flow,'hub_alive',return_value=False), \
                mock.patch.object(flow,'hosted_call',return_value={'state':'current','url':url}):
            flow.publish_hub(other,'docs/plans/admin/plan.md',{})
        self.assertEqual(json.loads((self.root/'.git/agent-skills/programs/admin.json').read_text())['root'],str(self.root/'elsewhere'))
        with mock.patch.object(flow,'hosted_settings',return_value=None),mock.patch.object(flow,'hosted_call') as call:
            self.assertEqual(flow.publish_hub(self.c,'docs/plans/admin/plan.md',{}),[])
        call.assert_not_called()
    def test_a_failed_hub_is_retried_said_by_program_view_and_named_by_doctor(self):
        url='https://deliveries.example.com/p/'+'d'*64
        folder=self.root/'.orchestration/program/admin';folder.mkdir(parents=True)
        (folder/'hosted-status.json').write_text(json.dumps({'spec':'hosted-delivery-status/1','state':'failed','code':'resume_required'}))
        patches=(mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'),
                 mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)))
        with patches[0],patches[1]:
            # doctor names the stopped hub, by its plan and the checkout it publishes from
            with mock.patch.object(flow,'hosted_call',return_value={'state':'current','url':url}):
                flow.publish_hub(self.c,'docs/plans/admin/plan.md',{})
            (folder/'hosted-status.json').write_text(json.dumps({'spec':'hosted-delivery-status/1','state':'failed','code':'resume_required'}))
            self.assertEqual(flow.hub_troubles(self.c),[
                'the hub for docs/plans/admin/plan.md stopped publishing (resume_required); run program-view --plan '
                f'docs/plans/admin/plan.md from {self.root} to start it again'])
            # program-view asks the stopped watcher to retry, where start would adopt it, and says what it answered
            with mock.patch.object(flow,'hosted_call',return_value={'state':'failed','code':'lease_held','url':url}) as call:
                said=flow.publish_hub(self.c,'docs/plans/admin/plan.md',{})
            self.assertEqual(call.call_args.args[1],'retry')
            self.assertIn('hosted hub: failed (lease_held)',said[-1])
            # one on its way up is waited for, never ended: the failure is still the last watcher's
            with mock.patch.object(flow,'hosted_call',return_value={'state':'pending','url':url}) as call, \
                 mock.patch.object(flow.hosted_module(ROOT),'starting',return_value={'pid':4242}):
                for held,operation in ((False,'start'),(True,'retry')):
                    with mock.patch.object(flow.hosted_module(ROOT),'locked',return_value=held):
                        flow.publish_hub(self.c,'docs/plans/admin/plan.md',{})
                    self.assertEqual(call.call_args.args[1],operation)
            # a publishing hub, or a Complete one, is no trouble
            (folder/'hosted-status.json').write_text(json.dumps({'spec':'hosted-delivery-status/1','state':'pending'}))
            self.assertEqual(flow.hub_troubles(self.c),[])
    def test_each_workflow_command_publishes_its_programs_hub(self):
        """plan-view, lead-init and lead-close each kick the hub with their plan; plan-view says so."""
        printed=[]
        with mock.patch.object(flow,'preview_config',return_value=SimpleNamespace(preview_plan=Path('docs/plans/admin/epic-1.md'))), \
                mock.patch.object(flow,'preview_lines',return_value=['plan preview: built']), \
                mock.patch.object(flow,'kick_hub',return_value="hosted hub: publishing docs/plans/admin/plan.md's hub") as kick, \
                mock.patch('builtins.print',side_effect=lambda *a,**k:printed.append(' '.join(map(str,a)))):
            flow.plan_view_command(SimpleNamespace(plan='docs/plans/admin/epic-1.md',stop=False,finish_handed=False))
        kick.assert_called_once()
        self.assertEqual(kick.call_args.args[1],Path('docs/plans/admin/epic-1.md'))
        self.assertEqual(printed,['plan preview: built',"hosted hub: publishing docs/plans/admin/plan.md's hub"])
        # A member's start and close publish its program's hub once the command has done its work; other lead commands
        # don't. Run through main, with the commands themselves stubbed.
        member=SimpleNamespace(plan=Path('docs/plans/admin/epic-1.md'),root=self.root)
        def leaves(_args):raise SystemExit(1)
        for command,name,kicked,stub in ((['lead-init'],'lead_init',True,None),(['lead-close'],'lead_close',True,None),
                                         (['lead-close'],'lead_close',True,leaves),
                                         (['lead-assign','PH-1','--lane','lane-1','--title','One'],'lead_assign',False,None),
                                         # A command that is no trigger publishes no hub, even when it exits with an error.
                                         (['lead-assign','PH-1','--lane','lane-1','--title','One'],'lead_assign',False,leaves)):
            # The configuration is cfg's stub alone: main() resolves none of this repository's deliveries.
            with self.subTest(command=command[0],exits=stub is not None), mock.patch.object(flow,name,side_effect=stub) as ran, mock.patch.object(flow,'cfg',return_value=member), \
                    mock.patch.object(flow,'Config',side_effect=flow.Stop("this case has no configuration but cfg's")), \
                    mock.patch.object(flow,'hubs_registered',return_value=False),mock.patch.object(flow,'listener_lines',return_value=[]), \
                    mock.patch.object(flow,'open_view_lines',return_value=[]),mock.patch.object(flow,'supervisor_line',return_value=None), \
                    mock.patch.object(flow,'hosted_line',return_value=None),mock.patch.object(flow,'hosted_info',return_value={'state':'disabled'}), \
                    mock.patch.object(flow,'kick_hub',return_value="hosted hub: publishing docs/plans/admin/plan.md's hub") as kick, \
                    mock.patch('builtins.print') as printed:
                code=None
                try:flow.main(command)
                except SystemExit as leaving:code=leaving.code
                # The command ran: the kick, or its absence, is the hook's doing, not a usage error's.
                ran.assert_called_once()
                # A close that leaves something open exits 1 as it said, and its hub is published all the same.
                if stub is leaves:self.assertEqual(code,1)
                self.assertEqual([call.args for call in kick.call_args_list],[(member,member.plan)] if kicked else [])
                if kicked:printed.assert_any_call("hosted hub: publishing docs/plans/admin/plan.md's hub")
        # program-view publishes what it built, and says so.
        with mock.patch.object(flow,'program_config',return_value=(self.c,'docs/plans/admin/plan.md')), \
                mock.patch.object(flow,'program_refresh',return_value=({'program':{'name':'Hub','state':'Drafting','headline':'Planning line 1.','note':None},'lines':[],'warnings':[]},self.root/'program.json',True,None)), \
                mock.patch.object(flow,'publish_hub',return_value=['hosted hub: https://deliveries.example.com/p/'+'d'*64]) as publish, \
                mock.patch.object(flow,'program_local_hub',return_value='local hub: http://127.0.0.1:1/program/admin/'), \
                mock.patch('builtins.print',side_effect=lambda *a,**k:printed_lines.append(' '.join(map(str,a)))) if (printed_lines:=[]) is not None else None:
            flow.program_view_command(SimpleNamespace(plan='docs/plans/admin/plan.md'))
        self.assertEqual(publish.call_args.args[:2],(self.c,'docs/plans/admin/plan.md'))
        self.assertIn('program-view: hosted hub: https://deliveries.example.com/p/'+'d'*64,printed_lines)
        self.assertEqual(printed_lines[-1],'program-view: local hub: http://127.0.0.1:1/program/admin/')
    def test_a_member_command_whose_configuration_names_no_plan_or_fails_still_ends_as_it_would(self):
        """hub_after never fails the command, and an error it swallows is said on stderr, never lost."""
        member=SimpleNamespace(plan=Path('docs/plans/admin/epic-1.md'),root=self.root)
        for name,config,kick_effect,said in (
                ('no plan',SimpleNamespace(root=self.root),None,''),
                ('no configuration',RuntimeError('no configuration'),None,'hosted hub: not published: RuntimeError: no configuration\n'),
                ('kick fails',member,KeyError('tokenEnv'),"hosted hub: not published: KeyError: 'tokenEnv'\n")):
            stderr=io.StringIO()
            with self.subTest(case=name), mock.patch.object(flow,'cfg',side_effect=[config] if isinstance(config,Exception) else None,return_value=config), \
                    mock.patch.object(flow,'kick_hub',side_effect=kick_effect) as kick,mock.patch('sys.stderr',stderr):
                flow.hub_after(SimpleNamespace(command='lead-init'))
                self.assertEqual(stderr.getvalue(),said)
                self.assertEqual(kick.called,config is member)
    def test_a_background_publish_that_cannot_start_says_so(self):
        flow.HOSTED_TOKENS[('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A')]=TOKEN
        self.addCleanup(flow.HOSTED_TOKENS.pop,('FIXTURE_PUBLISH_TOKEN',self.MEMBER['origin'],'repo_A'),None)
        with mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow.subprocess,'Popen',side_effect=PermissionError('denied')):
            self.assertEqual(flow.kick_hub(self.c,'docs/plans/admin/epic-1.md'),
                             'hosted hub: not published: program-view for docs/plans/admin/plan.md could not start (PermissionError)')
    def test_lead_close_restarts_a_dead_hub_only_after_it_decided_whether_its_checkout_stays(self):
        here=os.getcwd();os.chdir(self.root);self.addCleanup(os.chdir,here)
        self.registered('publishing')
        order=[]
        member=SimpleNamespace(plan=Path('docs/plans/admin/epic-1.md'),root=self.root)
        with mock.patch.object(flow,'lead_close',side_effect=lambda args:order.append('close')), \
                mock.patch.object(flow,'cfg',return_value=member),mock.patch.object(flow,'kick_hub',return_value=None), \
                mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
                mock.patch.object(flow,'supervisor_line',return_value=None),mock.patch.object(flow,'hosted_line',return_value=None), \
                mock.patch.object(flow,'hosted_info',return_value={'state':'disabled'}), \
                mock.patch.object(flow,'restart_hubs',side_effect=lambda c:order.append('restart') or []):
            with contextlib.suppress(SystemExit):flow.main(['lead-close'])
        self.assertEqual(order,['close','restart'])
    def test_any_command_but_the_hubs_own_runs_the_restart_check(self):
        here=os.getcwd();os.chdir(self.root);self.addCleanup(os.chdir,here)
        self.registered('publishing')
        for command,patched,expected in ((['doctor'],'doctor',True),(['program-view','--plan','docs/plans/admin/plan.md'],'program_view_command',False),
                                         (['program-cut','--plan','docs/plans/admin/plan.md'],'program_cut_command',False)):
            with self.subTest(command=command[0]), mock.patch.object(flow,patched), \
                    mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
                    mock.patch.object(flow,'restart_hubs',return_value=[]) as restart:
                with contextlib.suppress(SystemExit):flow.main(command)
                self.assertEqual(restart.called,expected)
    def test_the_watchers_collect_fetches_and_takes_the_forge_snapshot_only_when_one_is_due(self):
        # The snapshot sits beside the hub, where the binding puts it, whatever work directory the delivery file names.
        self.c.work='.work'
        forge=self.root/'.orchestration/program/admin/forge.json';forge.parent.mkdir(parents=True);forge.write_text('{}')
        with mock.patch.object(flow,'program_keys',return_value=[]),mock.patch.object(flow,'program_releases',return_value={}), \
                mock.patch.object(flow,'build_program_view',return_value=({},forge.with_name('program.json'),False)) as build, \
                mock.patch.object(flow,'program_forge_snapshot',return_value=({},None)) as snapshot:
            flow.program_refresh(self.c,'docs/plans/admin/plan.md',forge_after=flow.HUB_FORGE_SECONDS)
            self.assertEqual((build.call_args.kwargs['fetch'],snapshot.called),(False,False))
            os.utime(forge,(time.time()-flow.HUB_FORGE_SECONDS-1,)*2)
            flow.program_refresh(self.c,'docs/plans/admin/plan.md',forge_after=flow.HUB_FORGE_SECONDS)
            self.assertEqual((build.call_args.kwargs['fetch'],snapshot.called),(True,True))
    def test_the_hubs_cut_reads_the_program_with_the_watchers_forge_throttle(self):
        with mock.patch.object(flow,'hosted_settings',return_value=({},self.MEMBER)), \
                mock.patch.object(flow,'program_refresh',side_effect=RuntimeError('stop here')) as refresh:
            with self.assertRaises(RuntimeError):flow.hub_cut(self.c,'docs/plans/admin/plan.md')
        self.assertEqual(refresh.call_args.kwargs,{'forge_after':flow.HUB_FORGE_SECONDS})
    def test_a_hub_whose_program_json_is_gone_is_not_restarted(self):
        with mock.patch.object(flow,'registry_folder',return_value=self.root/'.git/agent-skills/deliveries'):
            self.registered('publishing')
            (self.root/'.orchestration/program/admin/program.json').unlink()
            with mock.patch.object(flow,'hub_alive',return_value=False),mock.patch.object(flow,'kick_hub') as kick:
                self.assertEqual(flow.restart_hubs(self.c),[])
            kick.assert_not_called()
    def test_the_restart_check_costs_one_git_call_in_a_repository_with_no_hub(self):
        here=os.getcwd();os.chdir(self.root);self.addCleanup(os.chdir,here)
        self.assertFalse(flow.hubs_registered())
        self.registered('publishing')
        self.assertTrue(flow.hubs_registered())


class WatchLogTests(unittest.TestCase):
    """Every watcher says why each attempt failed in hosted-watch.log beside the record it watches."""
    setUp=publisher_fixtures.CollectionTests.setUp
    write_state=publisher_fixtures.CollectionTests.write_state
    prepare_watch=publisher_fixtures.CollectionTests.prepare_watch
    def watch(self,api,collect):
        """Run the watcher until its status says failed, then take its record away so it exits."""
        clock=[0.0]
        def sleep(seconds):
            clock[0]+=seconds
            if hosted.status(self.state,self.config['hosted'],'APP-1')['state']=='failed':(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>180:self.fail('the watcher never failed')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=collect), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(self.arguments,self.inputs)
    def test_each_failed_attempt_is_one_line_in_the_watch_log(self):
        self.arguments=self.prepare_watch()
        def missing(arguments,inputs):raise hosted.PublishError('source_missing')
        failures=iter((hosted.PublishError('transport',transient=True),hosted.PublishError('source_missing')))
        def transient_then_missing(arguments,inputs):raise next(failures)
        fenced=FakeAPI();fenced.code='writer_fenced';viewer=FakeAPI()
        for name,api,collect,said in (('writer_fenced',fenced,lambda a,i:hosted.collect(i),[('writer_fenced',False)]),
                                      ('source_missing',viewer,missing,[('source_missing',False)]),
                                      # A transient failure is retried, and each attempt adds its own line.
                                      ('transient',viewer,transient_then_missing,[('transport',True),('source_missing',False)])):
            with self.subTest(name):
                for sidecar in (hosted.WATCH_LOG,hosted.STATUS):(self.state/sidecar).unlink(missing_ok=True)
                self.write_state()
                self.watch(api,collect)
                lines=[json.loads(line) for line in (self.state/hosted.WATCH_LOG).read_text().splitlines()]
                self.assertEqual([(line['code'],line['transient']) for line in lines],said)
                # An attempt that names no variable carries no name.
                self.assertEqual([set(line) for line in lines],[{'at','code','transient'}]*len(said))
                self.assertTrue(all(isinstance(line['at'],int) for line in lines))


class InstalledLifecycleTests(unittest.TestCase):
    """Exercise actual commands against the existing installed delivery fixture."""
    run_quietly=True
    @classmethod
    def setUpClass(cls):
        from tests import test_run_delivery as delivery
        cls.installed=delivery.installed_release()
    def setUp(self):
        from tests import test_run_delivery as delivery
        from tests import test_run_delivery_supervisor as supervisor
        publisher_fixtures.ReceiverTests.setUp(self)
        self.delivery=delivery;self.supervisor=supervisor
        self.fx=fx=delivery.Fixture(self.installed.generation,self.installed.receipt)
        self.addCleanup(fx.close);self.addCleanup(delivery.stop_supervisors,fx.tmp)
        self.path=supervisor.supervised(fx)
        self.state=fx.tmp/'record';OWNED.add(self.state)
        self.addCleanup(OWNED.discard,self.state);self.addCleanup(hosted.stop,self.state)
        before={number:signal.getsignal(number) for number in (signal.SIGTERM,signal.SIGHUP)}
        for number,prior in before.items():
            def interrupted(signum,frame,prior=prior):
                stop_owned()
                if callable(prior):return prior(signum,frame)
                raise KeyboardInterrupt()
            signal.signal(number,interrupted)
        self.addCleanup(lambda:[signal.signal(number,prior) for number,prior in before.items()])
        self.shim=fx.tmp/'hosted-shim';self.shim.mkdir()
        self.environment_log=fx.tmp/'child-environment.jsonl'
        self.base_shim=(
            'import http.client,os,sys,json\nReal=http.client.HTTPConnection\n'
            f'def fixture(host,port=None,timeout=None,context=None):\n assert host=="deliveries.example.com"\n return Real("127.0.0.1",{self.server.server_port},timeout=timeout)\n'
            'http.client.HTTPSConnection=fixture\n'
            f'with open({str(self.environment_log)!r},"a") as out:out.write(json.dumps([sys.argv,"FIXTURE_PUBLISH_TOKEN" in os.environ,"RUN_DELIVERY_HOSTED_FD" in os.environ])+"\\n")\n')
        (self.shim/'sitecustomize.py').write_text(self.base_shim)
        fx.env.update(FIXTURE_PUBLISH_TOKEN=TOKEN,PYTHONPATH=str(self.shim))
        (fx.main/'.agents/delivery-views.json').write_text(json.dumps(CFG))
        self.commit('Enable hosted fixture')
    def commit(self,message):
        self.delivery.commit(self.fx.main,message)
        self.delivery.sh('git','push','-q','origin','feature/FX-1',cwd=self.fx.main)
    def command(self,*argv,supervised=False):
        environment=self.supervisor.running(self.fx) if supervised else self.fx.env
        code,out=self.fx.flow(*argv,cwd=self.fx.main,env=environment)
        self.assertEqual(code,0,out)
        return out
    def wait_for(self,predicate,seconds=15):
        return self.supervisor.wait_for(predicate,'installed hosted lifecycle',seconds)
    def wait_named(self,what,predicate,seen,seconds=15):
        """Wait for `predicate`; past `seconds`, fail naming the wait and what `seen` last read, so the evidence says
        which wait expired and in what state."""
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.2)
        self.fail(f"{what} didn't happen within {seconds}s; last seen: {seen()}")
    def hosted_seen(self,cuts=None):
        status=hosted.read_json(self.state/hosted.STATUS,optional=True) or {}
        log=self.state/hosted.WATCH_LOG
        tail=log.read_text().splitlines()[-3:] if log.exists() else []
        made=sum(op=='snapshots' for op,_,_ in self.observed)
        return {'status':status.get('state'),'code':status.get('code'),'locked':hosted.locked(self.state/hosted.LOCK),
                'cuts':made if cuts is None else f'{made} (before the restart: {cuts})','watchLog':tail}
    def wait_archive_published(self,archive):
        self.wait_for(lambda:flow.hosted_info(None,archive=archive).get('state')=='final-published')
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK) and not hosted.locked(archive/hosted.LOCK))
        self.assertEqual(hosted.archive_status(archive)['state'],'final-published')
    def state_command(self,*argv):
        self.delivery.sh(sys.executable,'-B',self.fx.release/'skills/orchestrate-work/scripts/delivery_state.py',
                         '--dir',self.state,*argv,cwd=self.fx.main,env=self.fx.env)
    def isolate_supervisor_start(self,command):
        # Inject a parent-only start failure. The detached supervisor must still
        # receive the private credential and start its own hosted observer.
        (self.shim/'sitecustomize.py').write_text(self.base_shim+
            'def isolate(frame,event,arg):\n'
            f' if event=="call" and frame.f_code.co_name=={command!r} and "--resume" in sys.argv:\n'
            '  frame.f_globals["start_hosted"]=lambda *a,**kw:{"state":"failed"}\n  sys.settrace(None)\n return isolate\nsys.settrace(isolate)\n')
    def test_real_init_says_which_configured_secret_to_fix_and_publishes_nothing(self):
        secret='first-half second-half-0123456789'
        (self.fx.main/'.agents/delivery-views.json').write_text(json.dumps({**CFG,'scrubEnv':['SECRET_FIXTURE']}))
        self.commit('A configured secret the hosted publisher refuses')
        self.fx.env.update(SECRET_FIXTURE=secret)
        out=self.command('lead-init','--no-supervisor')
        self.assertIn('hosted: refused secret_unbounded: fix SECRET_FIXTURE, which the hosted publisher refuses as it is',out.splitlines())
        self.assertTrue(all(part not in out for part in secret.split()))
        status=hosted.read_json(self.state/hosted.STATUS)
        self.assertEqual((status['state'],status['code']),('failed','secret_unbounded'))
        self.assertFalse(hosted.locked(self.state/hosted.LOCK))
        self.assertFalse(any(op=='snapshots' for op,_,_ in self.observed))
    def test_real_init_resume_supervisor_stop_and_manual_close(self):
        out=self.command('lead-init','--no-supervisor')
        self.assertIn('hosted:',out)
        self.wait_for(lambda:hosted.locked(self.state/hosted.LOCK))
        public_id=hosted.read_json(self.state/hosted.IDENTITY)['publicId']
        self.wait_for(lambda:any(op=='snapshots' for op,_,_ in self.observed))
        pointer=self.fx.main/'.agent-skills/current';old_target=pointer.resolve()
        replacement=self.fx.tmp/'new-generation';replacement.mkdir();pointer.unlink();pointer.symlink_to(replacement)
        try:self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        finally:pointer.unlink();pointer.symlink_to(old_target)
        self.isolate_supervisor_start('lead_run')
        self.command('lead-run','--resume',supervised=True)
        self.wait_for(lambda:hosted.locked(self.state/hosted.LOCK))
        self.wait_for(lambda:hosted.read_json(self.state/hosted.STATUS).get('state')=='current')
        self.assertEqual(hosted.read_json(self.state/hosted.IDENTITY)['publicId'],public_id)
        stop=self.state.parent/'flow-log/FX-1.supervisor.stop';stop.write_text(json.dumps({'why':'held'}))
        lock=stop.with_name('FX-1.supervisor.lock')
        self.wait_for(lambda:not flow.read_lock(lock)[0])
        self.assertTrue(hosted.locked(self.state/hosted.LOCK))
        self.state_command('journal','--kind','delivery.closed','--data','{}')
        (self.state/'.hosted-unreferenced').write_text('active atomic staging body')
        self.command('lead-close','--without-compounding','the fixture closes early')
        closed=json.loads((self.state.parent/'flow-log/FX-1.closed.json').read_text())
        archive=Path(closed['archive'])/self.state.name
        self.wait_archive_published(archive)
        self.assertEqual(hosted.archive_status(archive)['state'],'final-published')
        self.assertEqual(hosted.read_json(archive/hosted.IDENTITY)['publicId'],public_id)
        self.assertFalse((archive/'.hosted-unreferenced').exists())
        rows=[json.loads(line) for line in self.environment_log.read_text().splitlines()]
        detached=[(present,fd) for argv,present,fd in rows if 'lead-run' in argv and '--resume' not in argv]
        self.assertIn((False,True),detached)
        generic=[present for argv,present,_ in rows if any(word in argv for word in ('collect','--state-config'))]
        self.assertTrue(generic);self.assertFalse(any(generic))
        self.assertTrue(any(auth=='Bearer '+TOKEN for _,auth,_ in self.observed))
    def test_real_base_change_restart_hands_the_publisher_its_token_and_its_next_cut_lands(self):
        # Each wait names itself and what it last saw, so a failure under load says which wait expired: the first
        # watcher, the stop, the restarted watcher's new cut, or its return to current.
        self.command('lead-init','--no-supervisor')
        current=lambda:(hosted.read_json(self.state/hosted.STATUS,optional=True) or {}).get('state')=='current'
        self.wait_named('the first watcher reaching current',current,self.hosted_seen)
        public_id=hosted.read_json(self.state/hosted.IDENTITY)['publicId']
        # What lead-sync stops before it moves the base: the watcher. Then the restart it runs once the move lands, from
        # a lead process that has quarantined the token, as lead-sync's own is.
        hosted.stop(self.state)
        self.wait_named('the stopped watcher freeing its lock',lambda:not hosted.locked(self.state/hosted.LOCK),self.hosted_seen)
        cuts=sum(op=='snapshots' for op,_,_ in self.observed)
        self.isolate_supervisor_start('lead_run')
        probe=('import json,sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import run_delivery as f;'
               'f.CFG=c=f.Config(Path.cwd(),"FX-1");f.hosted_settings(c);'
               'assert "FIXTURE_PUBLISH_TOKEN" not in __import__("os").environ;'
               'resume=[sys.executable,"-B",sys.argv[2],"--delivery","FX-1","lead-run","--resume"];'
               'print(f.resume_supervisor(c,resume).stdout)')
        resumed=self.delivery.sh(sys.executable,'-B','-c',probe,self.fx.tool.parent,self.fx.tool,cwd=self.fx.main,
                                 env=self.supervisor.running(self.fx))
        # Guards against a restart that never hands the publisher its token, or that publishes no new cut: either
        # leaves the count where the stop left it, and this wait fails naming it, with the watcher's own status.
        seen=lambda:{**self.hosted_seen(cuts),'resume':(resumed.stdout+resumed.stderr)[-400:]}
        self.wait_named('the restarted watcher publishing a new cut',
                        lambda:sum(op=='snapshots' for op,_,_ in self.observed)>cuts,seen)
        self.wait_named('the restarted watcher reaching current',current,seen)
        self.assertEqual(hosted.read_json(self.state/hosted.IDENTITY)['publicId'],public_id)
        log=self.state/hosted.WATCH_LOG
        self.assertNotIn('credential_invalid',log.read_text() if log.exists() else '')
    def test_real_automatic_close_freezes_finished_record_and_pending_normal_resume(self):
        data=json.loads(self.path.read_text());data.update(stories={},lanes={},finish=[])
        self.path.write_text(json.dumps(data));self.commit('An empty completed delivery')
        # A real collector hangs across close. The finalizer must create its
        # durable request and let local shutdown finish within its own budget.
        marker=self.fx.tmp/'blocked-collector'
        (self.shim/'sitecustomize.py').write_text(self.base_shim+
            f'if "collect" in sys.argv:\n import time\n open({str(marker)!r},"w").write(str(os.getpid()))\n time.sleep(60)\n'+
            'def budget(frame,event,arg):\n if event=="call" and frame.f_code.co_name=="finalize_hosted":\n  frame.f_globals["HOSTED_CLOSE_SECONDS"]=6\n  sys.settrace(None)\n return budget\nsys.settrace(budget)\n')
        self.command('lead-init',supervised=True)
        self.delivery.nothing_was_hard(self.fx.tmp/'flow-log')
        self.command('lead-compound','--not-required','--why','the fixture taught nothing new')
        self.wait_for(lambda:(self.state/hosted.TERMINAL).exists())
        intent=hosted.read_json(self.state/hosted.TERMINAL)
        self.assertEqual(hosted.finished_entry(hosted.record_document(self.state)),intent['entry'])
        self.assertTrue((self.fx.tmp/'archive/FX-1'/intent['source']/hosted.TERMINAL).exists())
        self.supervisor.wait_for(lambda:not flow.read_lock(self.state.parent/'flow-log/FX-1.supervisor.lock')[0],
                                 'bounded automatic close',15)
        self.wait_for(marker.exists)
        # The close ended pending: the live record's watcher is stopped, and only then the archive's own runs, its
        # owner record naming it.
        archived=self.fx.tmp/'archive/FX-1'/intent['source']
        self.wait_for(lambda:hosted.locked(archived/hosted.LOCK))
        self.wait_for(lambda:not hosted.locked(self.state/hosted.LOCK))
        owner=hosted.read_json(archived/hosted.OWNER)
        self.assertTrue(hosted.process_matches(owner))
        self.assertNotEqual(owner,hosted.read_json(self.state/hosted.OWNER,optional=True))
        OWNED.add(archived);self.addCleanup(OWNED.discard,archived)
        # The archive's watcher exits by itself once it publishes; a cleanup that races its exit is no failure.
        def stop_archive():
            with contextlib.suppress(OSError,hosted.PublishError):hosted.stop(archived)
        self.addCleanup(stop_archive)
        # The lead retires: the archive's watcher outlives it, its owner record still naming it.
        self.command('lead-retire')
        self.assertTrue(hosted.process_matches(hosted.read_json(archived/hosted.OWNER)))
        self.assertTrue(hosted.locked(archived/hosted.LOCK))
        # The viewer comes back: the shim no longer hangs collection, and the hung collector this test planted ends.
        (self.shim/'sitecustomize.py').write_text(self.base_shim)
        hung=int(marker.read_text())
        if hosted.process_started(hung) is not None:os.kill(hung,signal.SIGKILL)
        # With no command, the archive's own watcher publishes the final cut.
        # Read as the views read it, tolerating a status caught mid-write.
        self.supervisor.wait_for(lambda:flow.hosted_info(None,archive=archived).get('state')=='final-published',
                                 'the archive watcher publishes',120)
        self.wait_for(lambda:not hosted.locked(archived/hosted.LOCK))
        self.assertEqual(hosted.archive_status(archived)['state'],'final-published')

class LapsedLeaseTests(unittest.TestCase):
    """A delivery watcher resumes its own lapsed lease while its seat publishes the delivery, and a seat that passed
    delivery on never takes it back."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.state=Path(self.tmp.name)/'state';self.state.mkdir()
        self.config=views_common.validate_config(CFG);self.api=FakeAPI()
    def publisher(self,may_resume):
        return hosted.Publisher(self.state,self.config['hosted'],'APP-1',self.api,secret_values=[TOKEN],may_resume=may_resume)
    def test_a_delivery_resumes_its_own_lapse_only_while_its_seat_publishes_it(self):
        self.publisher(lambda:True).step(lambda:copy.deepcopy(VALID))
        for publishes,expected in ((False,'resume_required'),(True,'current')):
            with self.subTest(publishes=publishes):
                self.api.session_value['leaseUntil']=1;calls=len(self.api.calls)
                publisher=self.publisher(lambda:publishes)
                if publishes:
                    self.assertEqual(publisher.step(lambda:copy.deepcopy(VALID))['state'],expected)
                    sessions=[json.loads(call[2])['mode'] for call in self.api.calls[calls:] if call[1]=='session']
                    self.assertEqual(sessions,['resume'])
                else:
                    with self.assertRaisesRegex(hosted.PublishError,'^resume_required$'):publisher.step(lambda:copy.deepcopy(VALID))
                    self.assertNotIn('session',[call[1] for call in self.api.calls[calls:]])
    def test_a_running_watcher_resumes_its_own_lapse_only_while_its_seat_publishes(self):
        for publishes,state,code in ((True,'current',None),(False,'failed','resume_required')):
            with self.subTest(publishes=publishes):
                harness=WatchHarness('watch');harness.setUp();self.addCleanup(harness.doCleanups)
                api=FakeAPI();hosted.Publisher(harness.state,harness.config['hosted'],'APP-1',api).step(lambda:hosted.collect(harness.inputs))
                api.session_value['leaseUntil']=1;calls=len(api.calls)
                with mock.patch.object(hosted,'seat_publishes',return_value=publishes):
                    written=harness.watch(api,until=lambda status:status and status['state']==state)
                self.assertEqual((written['state'],written.get('code')),(state,code))
                sessions=[json.loads(call[2])['mode'] for call in api.calls[calls:] if call[1]=='session']
                self.assertEqual(sessions,['resume'] if publishes else [])
    def test_the_seat_publishes_an_unshared_record_or_one_it_holds_and_nothing_unreadable(self):
        for taken,publishes in ((None,True),(True,True),(False,False),(OSError('unreadable'),False)):
            with self.subTest(taken=taken):
                collab=SimpleNamespace(delivery_taken=mock.Mock(side_effect=taken) if isinstance(taken,Exception)
                                       else mock.Mock(return_value=taken))
                with mock.patch.object(hosted.render.review_state,'_collab',return_value=collab):
                    self.assertEqual(hosted.seat_publishes(self.state),publishes)
                collab.delivery_taken.assert_called_once_with(self.state)


class WatchHarness(unittest.TestCase):
    """The real watcher on CollectionTests' record and a fake viewer, on a fake clock, until `until` says stop."""
    setUp=publisher_fixtures.CollectionTests.setUp
    write_state=publisher_fixtures.CollectionTests.write_state
    prepare_watch=publisher_fixtures.CollectionTests.prepare_watch
    def watch(self,api,until):
        clock=[0.0]
        def sleep(seconds):
            clock[0]+=seconds
            if until(hosted.read_json(self.state/hosted.STATUS,optional=True)):(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>120:raise AssertionError('the watcher never reached the state')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(self.prepare_watch(),self.inputs)
        return hosted.read_json(self.state/hosted.STATUS)


class SinceTests(unittest.TestCase):
    """A status away from current says since when, kept across one stretch; current says none."""
    setUp=publisher_fixtures.CollectionTests.setUp
    write_state=publisher_fixtures.CollectionTests.write_state
    prepare_watch=publisher_fixtures.CollectionTests.prepare_watch
    def test_since_is_the_start_of_each_stretch_away_from_current(self):
        class Flaky(FakeAPI):
            def __init__(self):super().__init__();self.failures=[]
            def __call__(self,method,operation,body=None,headers=None):
                if self.failures and self.failures[0]==operation:
                    self.failures.pop(0);raise hosted.PublishError('transport',transient=True)
                return super().__call__(method,operation,body,headers)
        api=Flaky();api.failures=['snapshots']*3;clock=[0.0];written=[]
        write=hosted.write_status
        def record(directory,value):
            write(directory,value);written.append(hosted.read_json(directory/hosted.STATUS))
        def sleep(seconds):
            clock[0]+=seconds
            now=written[-1] if written else None
            if now and now['state']=='current' and len([w for w in written if w['state']=='current'])==1 and not api.failures:
                # Back to current; then a fresh change fails again.
                api.failures=['status'];self.document['meta']['headline']='Changed';self.write_state()
            states=[w['state'] for w in written]
            if 'current' in states and 'retrying' in states[states.index('current'):]:(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>600:self.fail('the watcher never came back')
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.time,'time',side_effect=lambda:1000+clock[0]),mock.patch.object(hosted,'write_status',side_effect=record), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            hosted.watch(self.prepare_watch(),self.inputs)
        states=[w['state'] for w in written]
        first=states.index('current')
        stretch=[w for w in written[:first] if w['state']=='retrying']
        self.assertEqual(len(stretch),3,written)
        # Each attempt's pending within the stretch keeps it too.
        self.assertTrue(all(w['since']==stretch[0]['since'] for w in written[written.index(stretch[0]):first]),written)
        self.assertEqual(len({w['since'] for w in stretch}),1,written)
        self.assertTrue(all('since' not in w for w in written if w['state']=='current'))
        # A pending before the first failure, or right after a current, starts no stretch of its own.
        self.assertTrue(all('since' not in w for w in written[:written.index(stretch[0])]),written)
        after=written[first+1:]
        self.assertTrue(all('since' not in w for w in after[:next(i for i,w in enumerate(after) if w['state']=='retrying')]),written)
        later=[w for w in written[first:] if w['state']=='retrying']
        self.assertTrue(later and later[0]['since']>stretch[0]['since'])
        # The status reader takes it, and an older status without it stays valid.
        self.assertEqual(hosted.status(self.state,self.config['hosted'],'APP-1')['since'],later[-1]['since'])


class WriteStatusTests(unittest.TestCase):
    """Every state away from current carries the stretch's since; current ends it; the reader refuses a bad one."""
    def test_each_away_state_keeps_the_stretchs_since_and_a_fresh_stretch_starts_its_own(self):
        directory=Path(tempfile.mkdtemp());self.addCleanup(shutil.rmtree,directory,True)
        clock=[1000.0]
        def write(state,**fields):
            with mock.patch.object(hosted.time,'time',return_value=clock[0]):
                hosted.write_status(directory,{'spec':'hosted-delivery-status/1','state':state,**fields})
            clock[0]+=10;return hosted.read_json(directory/hosted.STATUS)
        away=[('retrying',{'code':'transport'}),('failed',{'code':'writer_fenced'}),('stopped',{}),
              ('final-publication-pending',{'code':'final_publication_pending'})]
        first=[write(state,**fields)['since'] for state,fields in away]
        self.assertEqual(first,[1000000]*4)
        for state,fields in away:
            with self.subTest(state=state):
                write('current',receipt=None,sourceConfirmedAt=1)
                began=clock[0];self.assertEqual(write(state,**fields)['since'],int(began*1000))
    def test_status_refuses_a_since_that_is_no_whole_number(self):
        directory=Path(tempfile.mkdtemp());self.addCleanup(shutil.rmtree,directory,True)
        config=views_common.validate_config(CFG)['hosted']
        hosted.atomic(directory/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'retrying','code':'transport','since':'x'})
        with self.assertRaisesRegex(hosted.PublishError,'^status_corrupt$'):hosted.status(directory,config,'APP-1')


class PendingFinalTests(unittest.TestCase):
    """A close that ends pending keeps a watcher on its archive, and hosted-retry --pending sweeps the rest."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.state=self.root/'state';self.state.mkdir()
        self.archives=self.root/'archives'
        self.c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_log=self.root/'flow',flow_raw={'cleanup':{'archive':str(self.archives/'{delivery}')}},
            shelf=SimpleNamespace(json=lambda name:copy.deepcopy(CFG) if name=='.agents/delivery-views.json' else {'state':{'directory':'state'}}))
    def checkouts(self,generation='a'*40,pointed='a'*40):
        """A main checkout, a real repository whose .agent-skills/current points at `pointed`, and a lead checkout's
        generation `generation`: the close's config, run from the lead's."""
        main=self.root/'main';main.mkdir(exist_ok=True)
        if not (main/'.git').exists():
            subprocess.run(['git','init','-q','-b','main'],cwd=main,check=True,capture_output=True);quieten(main)
            (main/'.agents').mkdir()
            (main/'.agents/orchestration.json').write_text(json.dumps({'schemaVersion':'orchestration-binding/1','base':{'remote':'origin','ref':'main'}}))
            (main/'.agents/run-delivery.json').write_text(json.dumps({'schemaVersion':'delivery-flow/1'}))
        held=main/'.agent-skills';held.mkdir(exist_ok=True);(held/'generations'/pointed).mkdir(parents=True,exist_ok=True)
        (held/'current').unlink(missing_ok=True);(held/'current').symlink_to(held/'generations'/pointed)
        lead=self.root/'lead/.agent-skills/generations'/generation;lead.mkdir(parents=True,exist_ok=True)
        return SimpleNamespace(**{**vars(self.c),'main':main,'release':lead})
    def keep(self,c,stopped,**kw):
        calls=[];self.stop_timeouts=[]
        def call(c,operation,folder,key,**kw):
            calls.append((operation,folder));self.stop_timeouts.append(kw.get('timeout'));return {'state':stopped}
        with mock.patch.object(flow,'hosted_call',side_effect=call), \
             mock.patch.object(flow,'retry_archive',side_effect=lambda c,record,resume,**kw:calls.append(('retry',c.root,c.release,record,resume)) or {'state':'pending'}):
            flow.keep_pending_final(c,self.record,**kw)
        return calls
    def test_a_close_ending_pending_stops_the_live_watcher_and_only_then_starts_the_archives(self):
        self.record=record=self.archives/'APP-1'/'one'/'state'
        c=self.checkouts()
        # A live watcher stopped, or already gone: the archive's watcher starts from the main checkout's own generation,
        # which lead-retire leaves, never the lead checkout's, which it removes. Config is the real one.
        for stopped in ('stopped','not_running'):
            with self.subTest(stopped=stopped):
                self.assertEqual(self.keep(c,stopped,deadline=time.monotonic()+4),
                                 [('stop',self.state),('retry',c.main,(c.main/'.agent-skills/current').resolve(),record,True)])
                # The stop takes at most half of what is left, leaving the rest for the archive's watcher to start.
                self.assertLessEqual(self.stop_timeouts[0],2.0)
        # A live watcher that won't stop is left to retry, and no second watcher starts.
        self.assertEqual(self.keep(c,'failed'),[('stop',self.state)])
        # A main checkout whose pointer holds another generation, or none, can't keep a watcher past retire: the live one
        # is left to retry, and isn't stopped.
        self.assertEqual(self.keep(self.checkouts(pointed='b'*40),'stopped'),[])
        (c.main/'.agent-skills/current').unlink()
        self.assertEqual(self.keep(c,'stopped'),[])
        # With too little of the close's budget left to start the archive's watcher, the live one isn't stopped.
        self.assertEqual(self.keep(self.checkouts(),'stopped',deadline=time.monotonic()+1),[])
        module=flow.hosted_module(ROOT)
        for final,kept in (('final-publication-pending',True),('final-published',False)):
            with self.subTest(final=final),mock.patch.object(flow,'hosted_settings',return_value=(CFG,CFG['hosted'])), \
                 mock.patch.object(module,'record_document',return_value={}),mock.patch.object(module,'request_terminal'), \
                 mock.patch.object(flow,'start_hosted'),mock.patch.object(flow,'hosted_info',return_value={'state':final}), \
                 mock.patch.object(flow,'keep_pending_final') as keep:
                self.assertEqual(flow.finalize_hosted(self.c,self.archives/'APP-1'/'one',{'id':10},seconds=0.3)['state'],final)
                self.assertEqual(keep.called,kept)
    def test_hosted_retry_pending_retries_each_pending_archive_with_no_watcher_and_leaves_the_rest(self):
        module=flow.hosted_module(ROOT)
        states={}
        for delivery,name,state in (('APP-1','one','final-publication-pending'),('APP-2','two','final-published'),
                                    ('APP-3','three','final-publication-pending')):
            record=self.archives/delivery/name/'state';record.mkdir(parents=True)
            hosted.Publisher(record,CFG['hosted'],delivery);states[record]=state
        watched=self.archives/'APP-3'/'three'/'state'
        retried=[]
        with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
             mock.patch.object(module,'archive_status',side_effect=lambda record:{'state':states[record]}), \
             mock.patch.object(module,'locked',side_effect=lambda path:path.parent==watched), \
             mock.patch.object(flow,'retry_archive',side_effect=lambda c,record,resume,**kw:retried.append((record,resume)) or {'state':'pending'}), \
             mock.patch.object(flow,'hubs_registered',return_value=False), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            flow.main(['hosted-retry','--pending'])
        self.assertEqual(retried,[(self.archives/'APP-1'/'one'/'state',True)])
        self.assertEqual(printed.getvalue().splitlines(),[f"hosted: {self.archives/'APP-1'/'one'/'state'}: pending"])
    def archived(self,delivery,*,finished=True,published=None,terminal=None,updated='2026-11-15T00:00:01Z',
                 finish_mark='2026-11-15T00:00:01Z',noted=None):
        """An archive under the archive location: its record, closed at 00:00 and finished at `finish_mark` when
        `finished`, its state updated at `updated`, with an entry after the close at `noted` when given; its identity,
        holding a receipt published at `published` (ISO) when given; and a request in the `terminal` state when given."""
        record=self.archives/delivery/'closed'/'state';record.mkdir(parents=True)
        state=render.review_state.initial_state('Archived');state['meta']['updatedAt']=updated
        journal=[{'id':10,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}}]
        if noted is not None:journal.append({'id':11,'kind':'decision.recorded','at':noted,'subject':None,'lane':None,'data':{}})
        if finished:state['meta']['closing']={'started':{'entry':10,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':10,'at':finish_mark}}
        (record/'state.json').write_text(json.dumps(state));(record/'journal.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in journal))
        publisher=hosted.Publisher(record,CFG['hosted'],delivery,FakeAPI())
        if published is not None:
            publisher.step(lambda:copy.deepcopy(VALID))
            identity=hosted.read_json(record/hosted.IDENTITY)
            identity['receipt']['publishedAt']=int(render._milliseconds(published));hosted.atomic(record/hosted.IDENTITY,identity)
        if terminal is not None:
            intent=hosted.request_terminal(record,record,record,10,hosted.record_document(record))
            held=hosted.read_json(record/hosted.IDENTITY)['receipt']
            if terminal=='published-held':intent.update(state='published',digest=held['digest'],sourceFingerprint=held['sourceFingerprint'])
            elif terminal=='published':intent.update(state='published',digest='e'*64,sourceFingerprint='e'*64)
            else:intent['state']=terminal
            hosted.atomic(record/hosted.TERMINAL,intent)
        return record
    def test_hosted_retry_pending_retries_only_the_archives_that_owe_a_final_cut(self):
        """Pending is a final cut owed: a request that says it is owed and not published, or a close with no request
        whose viewer holds no cut published after the record's last write. Everything else is left alone, and says the
        state its watcher last wrote where its final isn't known to be held."""
        owed={self.archived('APP-1',published='2026-11-15T00:00:05Z',terminal='capture-pending'):'final-publication-pending',
              self.archived('APP-2',published='2026-11-15T00:00:05Z',terminal='final-publication-pending'):'final-publication-pending',
              self.archived('APP-3',published='2026-11-14T00:00:00Z'):'final-publication-pending',
              self.archived('APP-4'):'final-publication-pending',
              # After the close's entry, before its finish mark: a cut of a record that hadn't finished.
              self.archived('APP-10',published='2026-11-15T00:00:00.500Z'):'final-publication-pending',
              self.archived('APP-11',published='2026-11-15T00:00:05Z',terminal='publication-pending'):'final-publication-pending',
              # A receipt after two of the record's last-write stamps and before the third, for each of the three.
              self.archived('APP-12',published='2026-11-15T00:00:05Z',updated='2026-11-15T00:00:09Z'):'final-publication-pending',
              self.archived('APP-13',published='2026-11-15T00:00:05Z',finish_mark='2026-11-15T00:00:09Z'):'final-publication-pending',
              self.archived('APP-14',published='2026-11-15T00:00:05Z',noted='2026-11-15T00:00:09Z'):'final-publication-pending'}
        settled={self.archived('APP-5',published='2026-11-15T00:00:05Z',terminal='published-held'):'final-published',
                 self.archived('APP-6',published='2026-11-15T00:00:05Z',terminal='published'):'pending',
                 self.archived('APP-7',published='2026-11-15T00:00:05Z'):'final-published',
                 self.archived('APP-8',published='2026-11-15T00:00:01Z'):'final-published',
                 self.archived('APP-9',finished=False,published='2026-11-14T00:00:00Z'):'pending'}
        module=flow.hosted_module(ROOT)
        self.assertEqual({record:module.archive_status(record)['state'] for record in {**owed,**settled}},{**owed,**settled})
        retried=[]
        with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
             mock.patch.object(flow,'retry_archive',side_effect=lambda c,record,resume,**kw:retried.append(record) or {'state':'pending'}), \
             mock.patch.object(flow,'hubs_registered',return_value=False),contextlib.redirect_stdout(io.StringIO()):
            flow.main(['hosted-retry','--pending'])
        self.assertEqual(sorted(retried),sorted(owed))
    def test_a_close_with_no_request_whose_receipt_predates_it_is_still_retried(self):
        """Its retry makes the request, as an archive's retry always has, and starts the archive's watcher for it."""
        record=self.archived('APP-3',published='2026-11-14T00:00:00Z');started=[]
        with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
             mock.patch.object(flow,'hosted_settings',return_value=(CFG,CFG['hosted'])), \
             mock.patch.object(flow,'answered_call',side_effect=lambda *a,**kw:started.append(a) or {'state':'pending'}), \
             mock.patch.object(flow,'hubs_registered',return_value=False),contextlib.redirect_stdout(io.StringIO()):
            flow.main(['hosted-retry','--pending'])
        self.assertEqual([call[1] for call in started],['retry'])
        intent=hosted.read_json(record/hosted.TERMINAL)
        self.assertEqual((intent['entry'],intent['state']),(10,'capture-pending'))

class SecretIntakeTests(unittest.TestCase):
    """A configured secret holding whitespace can't be kept whole by the bounded cut, so the watcher refuses it."""
    setUp=publisher_fixtures.CollectionTests.setUp
    write_state=publisher_fixtures.CollectionTests.write_state
    prepare_watch=publisher_fixtures.CollectionTests.prepare_watch
    def watch(self,secret,reloaded=None):
        """Run the watcher with SECRET_FIXTURE configured and set to `secret`, until it fails or publishes once; with
        `reloaded`, a config it reads again after its first publish."""
        self.inputs.config['scrubEnv']=['SECRET_FIXTURE'] if reloaded is None else []
        api=FakeAPI();clock=[0.0];inputs=[self.inputs]
        def sleep(seconds):
            clock[0]+=seconds
            if reloaded is not None and any(call[1]=='snapshots' for call in api.calls) and inputs[0] is self.inputs:
                inputs[0]=SimpleNamespace(**{**vars(self.inputs),'config':reloaded});calls[0]=len(api.calls)
                return
            if (hosted.status(self.state,self.config['hosted'],'APP-1')['state'] in ('failed','current')
                    or any(call[1]=='snapshots' for call in api.calls)):(self.state/'state.json').unlink(missing_ok=True)
            if clock[0]>30:self.fail('the watcher neither failed nor published')
        calls=[None]
        with mock.patch.object(hosted,'load_inputs',side_effect=lambda arguments:inputs[0]),mock.patch.object(hosted,'Transport'), \
             mock.patch.object(hosted,'child_transport',return_value=api),mock.patch.object(hosted,'child_collect',side_effect=lambda a,i:hosted.collect(i)), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep), \
             mock.patch.object(hosted.signal,'signal'),mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'SECRET_FIXTURE':secret}):
            if not hasattr(self,'arguments'):self.arguments=self.prepare_watch()
            hosted.watch(self.arguments,self.inputs)
        self.reloaded_at=calls[0]
        return api
    def test_a_secret_holding_whitespace_halts_the_watcher_before_anything_publishes(self):
        for name,secret in (('a space','first-half second-half-0123456789'),('a newline','-----BEGIN KEY-----\nAAAA0123456789'),
                            ('a tab','first\tsecond-0123456789'),('a carriage return','first\r\nsecond-0123456789')):
            with self.subTest(name):
                for sidecar in ('state.json',hosted.STATUS):(self.state/sidecar).unlink(missing_ok=True)
                self.write_state()
                api=self.watch(secret)
                self.assertEqual(api.calls,[],'nothing reaches the transport')
                status=(self.state/hosted.STATUS).read_text()
                self.assertEqual((json.loads(status)['state'],json.loads(status)['code']),('failed','secret_unbounded'))
                # Like every state away from current, the refusal says since when.
                self.assertTrue(hosted.integer(json.loads(status)['since']))
                self.assertTrue(all(part not in status for part in secret.split()))
    def test_start_refuses_a_secret_holding_whitespace_by_its_name_and_never_its_value(self):
        self.inputs.config['scrubEnv']=['SECRET_FIXTURE']
        secret='first-half second-half-0123456789'
        with mock.patch.object(hosted,'load_inputs',return_value=self.inputs), \
             mock.patch.object(hosted.subprocess,'Popen',side_effect=AssertionError('no watcher starts')), \
             mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'SECRET_FIXTURE':secret}), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            code=hosted.main(['start','--config','views.json','--binding','binding.json','--state-dir',str(self.state),
                              '--key','APP-1','--generation',str(self.root)])
        self.assertEqual((code,json.loads(printed.getvalue())),(1,{'error':'secret_unbounded','name':'SECRET_FIXTURE'}))
        # Every view that reads the status sees the refusal too.
        status=hosted.read_json(self.state/hosted.STATUS)
        self.assertEqual((status['state'],status['code']),('failed','secret_unbounded'))
        self.assertTrue(hosted.integer(status['since']))
        self.assertTrue(all(part not in printed.getvalue() for part in secret.split()))
        with mock.patch.dict(os.environ,{'SECRET_FIXTURE':secret}):
            with self.assertRaises(hosted.PublishError) as refused:hosted.configured_secrets(self.inputs.config)
        self.assertEqual((refused.exception.code,refused.exception.name,str(refused.exception)),
                         ('secret_unbounded','SECRET_FIXTURE','secret_unbounded'))
    def test_a_running_watcher_whose_reloaded_config_names_a_secret_holding_whitespace_halts(self):
        reloaded={**self.inputs.config,'scrubEnv':['SECRET_FIXTURE']}
        api=self.watch('first-half second-half-0123456789',reloaded=reloaded)
        status=hosted.read_json(self.state/hosted.STATUS)
        self.assertEqual((status['state'],status['code']),('failed','secret_unbounded'))
        self.assertNotIn('snapshots',[call[1] for call in api.calls[self.reloaded_at:]])
        # The running watcher's refusal names its variable in the watch log, once, and never its value.
        said=(self.state/hosted.WATCH_LOG).read_text()
        self.assertEqual([{k:v for k,v in json.loads(line).items() if k!='at'} for line in said.splitlines()],
                         [{'code':'secret_unbounded','transient':False,'name':'SECRET_FIXTURE'}])
        self.assertTrue(all(part not in said for part in 'first-half second-half-0123456789'.split()))
    def test_the_gathered_secrets_hold_the_publishing_token_and_each_configured_value(self):
        config={**self.inputs.config,'scrubEnv':['SECRET_FIXTURE','UNSET_FIXTURE']}
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN,'SECRET_FIXTURE':'one-run-0123456789'}):
            os.environ.pop('UNSET_FIXTURE',None)
            self.assertEqual(sorted(hosted.configured_secrets(config)),sorted([TOKEN,'one-run-0123456789']))
    def test_a_config_without_scrub_env_still_gathers_the_token_and_refuses_one_holding_whitespace(self):
        config={'hosted':self.inputs.config['hosted']}
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':TOKEN}):
            self.assertEqual(hosted.configured_secrets(config),(TOKEN,))
        with mock.patch.dict(os.environ,{'FIXTURE_PUBLISH_TOKEN':'a token with spaces'}):
            with self.assertRaises(hosted.PublishError) as refused:hosted.configured_secrets(config)
        self.assertEqual((refused.exception.code,refused.exception.name),('secret_unbounded','FIXTURE_PUBLISH_TOKEN'))
    def test_a_secret_with_no_whitespace_publishes_as_before(self):
        api=self.watch('one-run-of-0123456789-with-no-space')
        self.assertTrue(any(call[1]=='snapshots' for call in api.calls))
        self.assertEqual(hosted.read_json(self.state/hosted.STATUS)['state'],'current')

class RetryUnderLoadTests(unittest.TestCase):
    """What a busy machine does to a publisher: a slow call, a read that crosses a publish, and one that fails once."""
    setUp=LifecycleTests.setUp
    def finished_archive(self):
        """A closed delivery's archive with its identity and its final cut requested but never captured."""
        hosted.Publisher(self.archive,self.views['hosted'],'APP-1')
        state=render.review_state.initial_state('Archived');at='2026-11-15T00:00:00Z'
        state.setdefault('meta',{})['closing']={mark:{'entry':10,'at':at} for mark in ('started','finished')}
        (self.archive/'state.json').write_text(json.dumps(state))
        (self.archive/'journal.jsonl').write_text(json.dumps({'id':10,'kind':'delivery.closed','at':at,'subject':None,'lane':None,'data':{}})+'\n')
        return hosted.request_terminal(self.archive,self.archive,self.archive,10,hosted.record_document(self.archive))
    def retry(self,**kw):
        with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            flow.hosted_retry(SimpleNamespace(archive=self.archive,resume=False,pending=False,**kw))
        [line]=printed.getvalue().splitlines()
        return json.loads(line)
    def test_a_retry_whose_publisher_call_never_answers_says_so_in_one_line(self):
        self.finished_archive();waits=[]
        def slow(argv,**kw):
            waits.append(kw['timeout']);raise subprocess.TimeoutExpired(argv,kw['timeout'])
        with mock.patch.object(flow,'run',side_effect=slow):
            self.assertEqual(self.retry(),{'state':'failed','code':'publisher_timeout'})
            with mock.patch.object(flow,'Config',return_value=self.c),mock.patch.object(flow,'repo',return_value=self.root):
                [line]=flow.retry_pending(self.c)
        self.assertTrue(line.endswith('failed (publisher_timeout)'),line)
        # Starting a watcher may itself take the whole of its own bound, so a retry waits longer than that.
        self.assertGreater(min(waits),hosted.OWNER_START_SECONDS+5)
    def test_a_retry_says_why_the_final_cut_is_still_pending(self):
        self.finished_archive();module=flow.hosted_module(ROOT)
        old={'at':1,'code':'writer_fenced','transient':False}
        for running,watcher,logged,said in ((True,'retrying','transport',{'code':'transport','watcher':'running'}),
                                            (True,'failed','resume_required',{'code':'resume_required','watcher':'halted'}),
                                            (False,'retrying','source_unavailable',{'code':'source_unavailable','watcher':'stopped'}),
                                            # A line an earlier watcher logged isn't this retry's reason.
                                            (False,'stopped',None,{'code':'final_publication_pending','watcher':'stopped'})):
            with self.subTest(running=running,watcher=watcher,logged=logged):
                (self.archive/hosted.WATCH_LOG).write_text(json.dumps(old)+'\n')
                def call(c,operation,folder,key,**kw):
                    hosted.write_status(self.archive,{'spec':'hosted-delivery-status/1','state':watcher,'code':logged or 'final_publication_pending'})
                    if logged:hosted.log_attempt(self.archive,logged,True)
                    return {'state':'pending'}
                held=iter([False])
                with mock.patch.object(flow,'hosted_call',side_effect=call),mock.patch.object(flow,'HOSTED_RETRY_SECONDS',.3), \
                     mock.patch.object(module,'locked',side_effect=lambda path:next(held,running)):
                    answer=self.retry()
                self.assertEqual(answer['state'],'final-publication-pending')
                self.assertEqual({name:answer.get(name) for name in said},said)
    def test_a_watcher_a_busy_machine_starts_slowly_is_waited_for_and_never_ended(self):
        inputs=SimpleNamespace(state_directory=self.state,root=self.root,config={'hosted':self.views['hosted'],'scrubEnv':[]})
        arguments=SimpleNamespace(operation='start',archive_root=None,resume=False,key='APP-1',generation=str(self.root),
                                  config='views.json',binding='binding.json')
        clock=[0.0];child=mock.Mock(pid=4242);child.poll.return_value=None
        def sleep(seconds):
            clock[0]+=seconds
            if clock[0]>12 and not (self.state/hosted.OWNER).exists():
                hosted.Publisher(self.state,self.views['hosted'],'APP-1');hosted.atomic(self.state/hosted.OWNER,{'pid':4242})
        with mock.patch.object(hosted.subprocess,'Popen',return_value=child),mock.patch.object(hosted,'watcher_environment',return_value={}), \
             mock.patch.object(hosted,'process_started',return_value='Mon Dec 21 00:00:00 2026'), \
             mock.patch.object(hosted,'locked',side_effect=lambda path:clock[0]>12), \
             mock.patch.object(hosted.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(hosted.time,'sleep',side_effect=sleep):
            self.assertIn('url',hosted.start(arguments,inputs))
        child.terminate.assert_not_called()
    def pending_publisher(self):
        """A publisher whose cut is on its way: its identity names a pending body, as a reader finds it mid-publish."""
        api=FakeAPI();publisher=hosted.Publisher(self.state,self.views['hosted'],'APP-1',api)
        real=api.__class__.__call__
        def lost(method,operation,body=None,headers=None):
            if operation=='snapshots':raise hosted.PublishError('transport',transient=True)
            return real(api,method,operation,body,headers)
        publisher.api=lost
        with self.assertRaises(hosted.PublishError):publisher.step(lambda:copy.deepcopy(VALID))
        self.assertIsNotNone(publisher.identity['pending'])
        publisher.api=api
        return publisher
    def test_a_status_read_that_crosses_a_publish_reads_the_cut_and_never_a_failure(self):
        publisher=self.pending_publisher();module=flow.hosted_module(ROOT);real=module.regular;crossed=[]
        def crossing(path,*args):
            # The publisher's next pass lands between the reader's identity and the pending body it names.
            if path.name.startswith(hosted.PENDING_PREFIX) and not crossed:
                crossed.append(True);result=publisher.step(lambda:copy.deepcopy(VALID))
                hosted.write_status(self.state,{'spec':'hosted-delivery-status/1',**result})
            return real(path,*args)
        with mock.patch.object(module,'regular',side_effect=crossing),mock.patch.object(module,'process_matches',return_value=True):
            info=flow.hosted_info(self.c)
        self.assertTrue(crossed);self.assertNotIn('hosted_status_unavailable',info.values());self.assertIn(info['state'],('pending','current'))
    def test_an_archive_status_that_crosses_a_publish_reads_again(self):
        publisher=self.pending_publisher();real=hosted.regular;crossed=[]
        def crossing(path,*args):
            if path.name.startswith(hosted.PENDING_PREFIX) and not crossed:
                crossed.append(True);publisher.step(lambda:copy.deepcopy(VALID))
            return real(path,*args)
        with mock.patch.object(hosted,'regular',side_effect=crossing),mock.patch.object(hosted,'status',side_effect=hosted.status_once):
            self.assertIn('url',hosted.archive_status(self.state))
        self.assertTrue(crossed)
    def launched(self):
        """A process standing for a watcher a killed start left behind, recorded and without the lock."""
        script=self.root/'hosted.py';script.write_text('import time\ntime.sleep(30)\n')
        child=subprocess.Popen([sys.executable,'-B',str(script),'watch'],start_new_session=True)
        self.addCleanup(child.wait,5);self.addCleanup(child.kill)
        hosted.atomic(self.state/hosted.STARTING,{'pid':child.pid,'started':hosted.process_started(child.pid),
            'scriptDigest':hashlib.sha256(script.read_bytes()).hexdigest(),'generation':'b'*64})
        return child
    def test_stop_ends_a_watcher_that_is_still_starting_and_the_status_does_not_call_it_gone(self):
        self.assertFalse(hosted.stop(self.state))
        hosted.Publisher(self.state,self.views['hosted'],'APP-1');child=self.launched()
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':'pending'})
        self.assertEqual(flow.hosted_info(self.c)['state'],'pending')
        self.assertIn(child.pid,flow.owned_hosted_processes(self.c))
        # A hub's or a preview's starting watcher counts as running: a restart would only end it.
        self.assertTrue(flow.hub_alive(self.c,self.state));self.assertTrue(flow.preview_publisher_runs(self.c,self.state))
        reaper=threading.Thread(target=child.wait);reaper.start();self.addCleanup(reaper.join,5)
        self.assertTrue(hosted.stop(self.state));reaper.join(5)
        self.assertEqual(child.returncode,-signal.SIGTERM);self.assertFalse(hosted.stop(self.state))
        self.assertFalse(flow.hub_alive(self.c,self.state));self.assertFalse(flow.preview_publisher_runs(self.c,self.state))
    def test_a_starting_watcher_is_known_though_ps_is_slow_and_no_member_starts_its_hub_again(self):
        self.launched();real=hosted.process_matches;asked=[]
        def slow(record):
            asked.append(True);return len(asked)>1 and real(record)
        with mock.patch.object(hosted,'process_matches',side_effect=slow):self.assertIsNotNone(hosted.starting(self.state))
        arguments=SimpleNamespace(hub_folder=str(self.state),hub_root=str(self.root),hub_command='["true"]')
        with mock.patch.object(hosted,'watcher_environment',side_effect=AssertionError('the hub on its way is left')):
            self.assertIsNone(hosted.kick_hub(arguments,None,None))
    def test_a_second_start_waits_for_the_one_on_its_way_and_a_resumed_one_replaces_it(self):
        inputs=SimpleNamespace(state_directory=self.state,root=self.root,config={'hosted':self.views['hosted'],'scrubEnv':[]})
        base=dict(archive_root=None,key='APP-1',generation=str(self.root),config='views.json',binding='binding.json')
        digest=lambda data:hashlib.sha256(data).hexdigest()
        record={'pid':4242,'started':'Mon Dec 21 00:00:00 2026','scriptDigest':digest(Path(hosted.__file__).read_bytes()),
                'generation':digest(str(self.root.resolve()).encode()),'archiveRoot':digest(str(self.state).encode())}
        hosted.Publisher(self.state,self.views['hosted'],'APP-1')
        for resume,launches in ((False,0),(True,1)):
            with self.subTest(resume=resume),mock.patch.object(hosted,'starting',return_value=record), \
                 mock.patch.object(hosted,'locked',return_value=False),mock.patch.object(hosted,'came_up',return_value=True) as up, \
                 mock.patch.object(hosted,'stop') as stop,mock.patch.object(hosted,'watcher_environment',return_value={}), \
                 mock.patch.object(hosted.subprocess,'Popen',return_value=mock.Mock(pid=5151)) as popen, \
                 mock.patch.object(hosted,'process_started',return_value='Mon Dec 21 00:00:01 2026'):
                hosted.start(SimpleNamespace(operation='start',resume=resume,**base),inputs)
                self.assertEqual((popen.call_count,stop.call_count),(launches,launches))
                self.assertEqual(up.call_args.args[1],5151 if launches else 4242)
    def test_an_identity_that_stays_corrupt_still_reads_as_unavailable(self):
        publisher=self.pending_publisher()
        publisher.pending_path(publisher.identity['pending']['digest']).unlink()
        self.assertEqual(flow.hosted_info(self.c),{'state':'failed','code':'hosted_status_unavailable'})


class WatcherSurvivesTests(unittest.TestCase):
    """A watcher outlives one bad read, and one that can't go on says why."""
    setUp=publisher_fixtures.CollectionTests.setUp
    write_state=publisher_fixtures.CollectionTests.write_state
    prepare_watch=publisher_fixtures.CollectionTests.prepare_watch
    watch=WatchHarness.watch
    def test_a_read_that_fails_once_does_not_stop_the_watcher(self):
        real=hosted.monitor_liveness;seen=[]
        def probed(alive,stop):
            for error in (hosted.PublishError('source_invalid'),OSError('busy'),ValueError('half a line')):
                with mock.patch.object(hosted,'read_terminal',side_effect=error):seen.append(alive())
            return real(alive,stop)
        with mock.patch.object(hosted,'monitor_liveness',side_effect=probed):
            ended=self.watch(FakeAPI(),lambda status:(status or {}).get('state')=='current')
        self.assertEqual(seen,[True]*3);self.assertEqual(ended['state'],'current')
    def test_a_final_cuts_deadline_still_ends_the_watcher_when_its_request_cannot_be_read(self):
        real=hosted.monitor_liveness;seen=[];now=int(time.time()*1000)
        def probed(alive,stop):
            with mock.patch.object(hosted,'read_terminal',return_value={'retryUntil':now-1}):seen.append(alive())
            with mock.patch.object(hosted,'read_terminal',side_effect=OSError('busy')):seen.append(alive())
            return real(lambda:True,stop)
        with mock.patch.object(hosted,'monitor_liveness',side_effect=probed):
            self.watch(FakeAPI(),lambda status:(status or {}).get('state')=='current')
        self.assertEqual(seen,[False]*2)
    def window(self,archive_root,reads):
        """What the watcher's window check says for each of `reads`, a request or a refusal `read_terminal` gives."""
        arguments=self.prepare_watch()
        if archive_root is not None:arguments.archive_root=str(archive_root)
        real=hosted.monitor_liveness;seen=[]
        def probed(alive,stop):
            for read in reads:
                with mock.patch.object(hosted,'read_terminal',**({'side_effect':read} if isinstance(read,Exception) else {'return_value':read})):
                    seen.append(alive())
            return real(lambda:True,stop)
        with mock.patch.object(self,'prepare_watch',return_value=arguments),mock.patch.object(hosted,'monitor_liveness',side_effect=probed):
            self.watch(FakeAPI(),lambda status:(status or {}).get('state')=='current')
        return seen
    def test_an_archives_watcher_ends_once_its_request_cant_be_read_for_any_reason_or_its_window_has(self):
        now=int(time.time()*1000)
        reads=[hosted.PublishError('terminal_corrupt'),hosted.PublishError('sidecar_unreadable',transient=True),OSError('busy'),
               ValueError('half a line'),None,{'retryUntil':now-1},{'retryUntil':now+600000}]
        self.assertEqual(self.window(self.state,reads),[False]*6+[True])
    def test_a_live_deliverys_watcher_goes_on_while_its_record_does_whether_or_not_its_request_can_be_read(self):
        now=int(time.time()*1000);other=self.root/'archives';other.mkdir()
        reads=[hosted.PublishError('terminal_corrupt'),hosted.PublishError('sidecar_corrupt'),OSError('busy'),None,
               {'retryUntil':now+600000},hosted.PublishError('terminal_corrupt'),{'retryUntil':now-1},OSError('busy')]
        # A deadline it read still stands through a read that fails: only one it ended stops it.
        self.assertEqual(self.window(other,reads),[True]*6+[False]*2)
    def test_a_pass_or_retry_file_unreadable_once_is_tried_again_and_publishes(self):
        arguments=self.prepare_watch();viewer=FakeAPI()
        for name in (hosted.TERMINAL,hosted.RETRY):
            with self.subTest(name),mock.patch.object(self,'prepare_watch',return_value=arguments):
                self.write_state();(self.state/hosted.STATUS).unlink(missing_ok=True)
                real=hosted.regular;failed=[]
                def once(path,*args):
                    if path.name==name and watching and not failed:
                        failed.append(True);raise hosted.PublishError('sidecar_unreadable',transient=True)
                    return real(path,*args)
                watching=[];monitor=hosted.monitor_liveness
                @contextlib.contextmanager
                def quiet(alive,stop):
                    watching.append(True);yield
                with mock.patch.object(hosted,'regular',side_effect=once),mock.patch.object(hosted,'monitor_liveness',side_effect=quiet):
                    ended=self.watch(viewer,lambda status:(status or {}).get('state')=='current')
                self.assertTrue(failed);self.assertEqual(ended['state'],'current')
    def test_a_halted_watcher_stays_failed_through_a_read_that_fails_once(self):
        api=FakeAPI();api.code='writer_fenced';real=hosted.read_terminal;states=[]
        def once(*args):
            halted=(hosted.read_json(self.state/hosted.STATUS,optional=True) or {}).get('state')=='failed'
            if halted and not failed:failed.append(True);raise hosted.PublishError('sidecar_unreadable',transient=True)
            return real(*args)
        failed=[]
        def until(status):
            if failed:states.append((status['state'],status['code']))
            return len(states)>4
        with mock.patch.object(hosted,'read_terminal',side_effect=once):self.watch(api,until)
        self.assertTrue(failed);self.assertEqual(set(states),{('failed','writer_fenced')})
    def test_a_record_reopened_while_a_failed_final_cut_waits_drops_its_old_request(self):
        """The record is reopened for real: work lands after its close while its final cut waits on a failure, and the
        watcher drops the request for the close it no longer has."""
        arguments=self.prepare_watch();approved=self.root/'approved';approved.mkdir();arguments.archive_root=str(approved)
        self.document['meta']['closing']={'started':{'entry':1,'at':'2026-11-15T00:00:00Z'},'finished':{'entry':1,'at':'2026-11-15T00:00:01Z'}}
        self.write_state()
        journal=self.state/'journal.jsonl'
        journal.write_text(json.dumps({'id':1,'kind':'delivery.closed','at':'2026-11-15T00:00:00Z','subject':None,'lane':None,'data':{}})+'\n')
        intent={'entry':1,'source':'.','retryUntil':int(time.time()*1000)+600000};dropped=[]
        def reading(*args):return intent if (self.state/hosted.TERMINAL).exists() else None
        failed=[]
        def failing(*args,**kw):
            # The final cut fails, and the work that reopens the record lands while it waits.
            if not failed:
                with journal.open('a') as stream:
                    stream.write(json.dumps({'id':2,'kind':'lane.assigned','at':'2026-11-15T00:01:00Z','subject':'APP-2','lane':'one','data':{'title':'New work'}})+'\n')
            failed.append(True);raise hosted.PublishError('transport',transient=True)
        (self.state/hosted.TERMINAL).write_text('{}')
        reopened=[]
        def until(status):
            if failed:
                dropped.append(not (self.state/hosted.TERMINAL).exists())
                if not reopened:reopened.append(hosted.finished_entry(hosted.record_document(self.state)))
            return len(dropped)>3
        self.assertEqual(hosted.finished_entry(hosted.record_document(self.state)),1)
        with mock.patch.object(self,'prepare_watch',return_value=arguments),mock.patch.object(hosted,'read_terminal',side_effect=reading), \
             mock.patch.object(hosted,'terminal_step',side_effect=failing), \
             mock.patch.object(hosted,'retry_delay',return_value=60):
            self.watch(FakeAPI(),until)
        self.assertEqual(reopened,[None])
        self.assertEqual(dropped[1:],[True]*(len(dropped)-1));self.assertEqual(len(failed),1)
    def test_an_unreadable_sidecar_is_a_busy_moment(self):
        with mock.patch.object(hosted.os,'open',side_effect=OSError('busy')),self.assertRaises(hosted.PublishError) as raised:
            hosted.regular(self.state/hosted.STATUS)
        self.assertEqual((raised.exception.code,raised.exception.transient),('sidecar_unreadable',True))
    def test_a_fault_that_stays_is_tried_at_its_backoff_and_not_every_pass(self):
        with mock.patch.object(hosted,'selected_files',side_effect=ValueError('stays')),self.assertRaisesRegex(AssertionError,'never reached'):
            self.watch(FakeAPI(),lambda status:False)
        self.assertLess(len((self.state/hosted.WATCH_LOG).read_text().splitlines()),20)
    def test_a_new_watcher_does_not_keep_the_failure_an_earlier_one_left(self):
        arguments=self.prepare_watch()
        hosted.Publisher(self.state,self.config['hosted'],'APP-1')
        hosted.write_status(self.state,{'spec':'hosted-delivery-status/1','state':'failed','code':'resume_required'})
        since=hosted.read_json(self.state/hosted.STATUS)['since'];real=hosted.atomic;seen=[]
        def owning(path,value,**kw):
            if path.name==hosted.OWNER:seen.append(hosted.read_json(self.state/hosted.STATUS))
            return real(path,value,**kw)
        with mock.patch.object(self,'prepare_watch',return_value=arguments),mock.patch.object(hosted,'atomic',side_effect=owning):
            self.watch(FakeAPI(),lambda status:(status or {}).get('state')=='current')
        self.assertEqual([(status['state'],status.get('code'),status['since']) for status in seen],[('pending',None,since)])
    def test_an_unexpected_error_in_a_pass_is_logged_and_the_next_pass_publishes(self):
        real=hosted.selected_files;raised=[]
        def once(directory):
            if not raised:raised.append(True);raise ValueError('a fault no code names')
            return real(directory)
        with mock.patch.object(hosted,'selected_files',side_effect=once):
            ended=self.watch(FakeAPI(),lambda status:(status or {}).get('state')=='current')
        self.assertEqual(ended['state'],'current')
        [line]=[json.loads(line) for line in (self.state/hosted.WATCH_LOG).read_text().splitlines()]
        self.assertEqual((line['code'],line['transient']),('source_unavailable',True))
    def test_a_watcher_that_cannot_go_on_leaves_its_reason(self):
        arguments=self.prepare_watch();(self.state/hosted.RETRY).write_text('{"nonce":1}')
        with mock.patch.object(self,'prepare_watch',return_value=arguments),self.assertRaisesRegex(hosted.PublishError,'retry_corrupt'):
            self.watch(FakeAPI(),lambda status:False)
        status=hosted.read_json(self.state/hosted.STATUS)
        self.assertEqual((status['state'],status['code']),('failed','retry_corrupt'))
        self.assertEqual(json.loads((self.state/hosted.WATCH_LOG).read_text())['code'],'retry_corrupt')


class HostedStoppedTests(unittest.TestCase):
    """A publisher that stopped is said to have stopped wherever the lead looks, and never called current."""
    setUp=LifecycleTests.setUp
    def status(self,state,**fields):
        hosted.atomic(self.state/hosted.STATUS,{'spec':'hosted-delivery-status/1','state':state,**fields})
    def published(self):
        """An identity whose viewer took a cut, its status current; the URL the line names."""
        self.viewer=getattr(self,'viewer',None) or FakeAPI()
        publisher=hosted.Publisher(self.state,self.views['hosted'],'APP-1',self.viewer)
        result=publisher.step(lambda:copy.deepcopy(VALID))
        self.status(**{'state':'current',**{k:v for k,v in result.items() if k!='state'}})
        return CFG['hosted']['origin']+'/d/'+publisher.identity['publicId']
    def owner(self,running):
        """The owner record, written once, read as running or not."""
        if not (self.state/hosted.OWNER).exists():
            hosted.atomic(self.state/hosted.OWNER,{'pid':4242,'started':'Mon Dec 21 00:00:00 2026','scriptDigest':'a'*64,'generation':'b'*64})
        return mock.patch.object(flow.hosted_module(ROOT),'process_matches',return_value=running)
    def tokens(self,present=True):
        return mock.patch.object(flow,'HOSTED_TOKENS',{('FIXTURE_PUBLISH_TOKEN',CFG['hosted']['origin'],'repo_A'):TOKEN} if present else {})
    def test_a_failed_publisher_is_said_with_its_code_since_and_fix_and_is_one_lead_item(self):
        url=self.published();since=1797840000000
        self.status('failed',code='resume_required',since=since)
        at=flow.utc_stamp(since/1000)
        for present,fix in ((True,'hosted-retry --resume'),(False,'lead-run --resume')):
            with self.subTest(token=present),self.owner(True),self.tokens(present):
                self.assertEqual(flow.hosted_line(self.c),
                                 f'hosted: failed (resume_required since {at}) {url}; fix: {flow.flow_command()} {fix}')
        with self.owner(True),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True):
            [item]=flow.hosted_needs(self.c)
        self.assertEqual((item['kind'],item['who'],item['holding'],item['since']),('hostedStopped','lead',False,at))
        self.assertIn('resume_required',item['text']);self.assertIn('hosted-retry --resume',item['text'])
        # Back to current, its owner running: no item, and the line says current alone.
        self.published()
        with self.owner(True),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True):
            self.assertEqual(flow.hosted_needs(self.c),[])
            self.assertEqual(flow.hosted_line(self.c),f'hosted: current {url}')
    def test_a_current_status_whose_owner_is_gone_reads_stopped_never_current(self):
        url=self.published()
        for state in ('current','pending','retrying'):
            with self.subTest(state=state):
                info=hosted.read_json(self.state/hosted.STATUS);info['state']=state
                if state=='retrying':info['code']='transport'
                if state!='current':info.pop('receipt',None);info.pop('sourceConfirmedAt',None)
                hosted.atomic(self.state/hosted.STATUS,info)
                with self.owner(False),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True), \
                        mock.patch.object(flow,'hub_troubles',return_value=[]):
                    said=flow.hosted_info(self.c)
                    self.assertEqual((said['state'],said['code']),('stopped','owner_gone'))
                    line=flow.hosted_line(self.c)
                    self.assertNotIn('current',line.split(' (')[0])
                    self.assertTrue(line.endswith(f'; fix: {flow.flow_command()} hosted-retry --resume'),line)
                    [item]=flow.hosted_needs(self.c)
                    self.assertIn('hosted-retry --resume',item['text'])
                    self.assertEqual(flow.Doctor.hosted(SimpleNamespace(c=self.c))[0],'warn')
                self.published()
    def test_owner_gone_dates_from_the_newest_of_its_files_or_its_last_confirmation(self):
        self.published();now=time.time()
        with self.owner(False):pass
        for name,age in ((hosted.OWNER,3*3600),(hosted.IDENTITY,2*3600),(hosted.STATUS,60)):
            os.utime(self.state/name,(now-age,now-age))
        status=hosted.read_json(self.state/hosted.STATUS)
        status['sourceConfirmedAt']=1;status['receipt']['sourceConfirmedAt']=1
        hosted.atomic(self.state/hosted.STATUS,status);os.utime(self.state/hosted.STATUS,(now-60,now-60))
        with self.owner(False),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True):
            said=flow.hosted_info(self.c)
            self.assertEqual(said['since'],int((now-60)*1000))
            [item]=flow.mark_overdue(flow.hosted_needs(self.c),now,flow.attention_limits(self.c))
        self.assertNotIn('overdue',item)
        # A last confirmation later than every file is when the stretch began.
        status['sourceConfirmedAt']=int((now-10)*1000)
        hosted.atomic(self.state/hosted.STATUS,status);os.utime(self.state/hosted.STATUS,(now-60,now-60))
        with self.owner(False):
            self.assertEqual(flow.hosted_info(self.c)['since'],int((now-10)*1000))
        # Only the receipt's confirmation is later, then the identity file is the newest of all.
        status['sourceConfirmedAt']=1;status['receipt']['sourceConfirmedAt']=int((now-20)*1000)
        hosted.atomic(self.state/hosted.STATUS,status);os.utime(self.state/hosted.STATUS,(now-60,now-60))
        with self.owner(False):
            self.assertEqual(flow.hosted_info(self.c)['since'],int((now-20)*1000))
        os.utime(self.state/hosted.IDENTITY,(now-5,now-5))
        with self.owner(False):
            self.assertEqual(flow.hosted_info(self.c)['since'],int((now-5)*1000))
    def test_retrying_is_an_item_only_once_it_stood_longer_than_the_leads_limit(self):
        self.published();now=time.time()
        for minutes,items in ((10,0),(31,1)):
            with self.subTest(minutes=minutes):
                self.status('retrying',code='transport',since=int((now-minutes*60)*1000))
                with self.owner(True),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True):
                    self.assertEqual(len(flow.hosted_needs(self.c)),items)
        # A configured limit is the one read: five minutes makes ten minutes of retrying an item.
        self.c.flow_raw={**self.c.flow_raw,'attention':{'leadSeconds':300}}
        self.status('retrying',code='transport',since=int((now-10*60)*1000))
        with self.owner(True),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=True):
            self.assertEqual(len(flow.hosted_needs(self.c)),1)
    def test_a_final_is_said_without_its_code_or_since(self):
        url=self.published()
        for state in ('final-published','final-publication-pending'):
            with self.subTest(state=state):
                info=hosted.read_json(self.state/hosted.STATUS)
                hosted.atomic(self.state/hosted.STATUS,{**info,'state':state,'code':'final_publication_pending','since':1797840000000})
                with self.owner(False),self.tokens():
                    self.assertEqual(flow.hosted_line(self.c),f'hosted: {state} {url}')
    def test_needs_you_itself_lists_the_item_and_ages_it(self):
        from tests import test_waits as waits
        item={'holding':False,'source':'hosted-status.json in the record','text':'t','clears':'c','kind':'hostedStopped',
              'who':'lead','since':'2026-12-21T00:00:00Z','fields':{'state':'failed','code':'resume_required','command':'x','detail':'d'}}
        with mock.patch.object(waits.run_delivery,'hosted_needs',lambda c:[dict(item)]):
            [listed]=[i for i in waits.NeedsYouRowTests.needs_you(None,waits.record()) if i['kind']=='hostedStopped']
        self.assertEqual((listed['said']['headline'],listed['overdue']['level']),('The hosted page stopped updating','operator'))
    def test_a_seat_that_does_not_publish_the_delivery_gets_no_item_no_fix_and_no_warning(self):
        url=self.published();self.status('failed',code='resume_required',since=1797840000000)
        with self.owner(True),self.tokens(),mock.patch.object(flow,'delivery_publishes',return_value=False), \
                mock.patch.object(flow,'hub_troubles',return_value=[]):
            self.assertEqual(flow.hosted_needs(self.c),[])
            line=f'hosted: failed (resume_required since {flow.utc_stamp(1797840000)}) {url}'
            self.assertEqual(flow.hosted_line(self.c),line)
            self.assertEqual(flow.Doctor.hosted(SimpleNamespace(c=self.c)),('ok',line))
    def test_an_archive_s_line_names_no_seat_s_fix(self):
        said={'state':'failed','code':'resume_required','since':1797840000000}
        with mock.patch.object(flow,'hosted_info',return_value=said):
            self.assertEqual(flow.hosted_line(None,archive='archive'),
                             f'hosted: failed (resume_required since {flow.utc_stamp(1797840000)})')
    def test_doctor_warns_on_a_stopped_publisher_naming_the_fix(self):
        url=self.published();self.status('failed',code='resume_required',since=1797840000000)
        with self.owner(True),self.tokens(),mock.patch.object(flow,'hub_troubles',return_value=[]):
            verdict,detail=flow.Doctor.hosted(SimpleNamespace(c=self.c))
        self.assertEqual(verdict,'warn')
        self.assertIn(f'hosted: failed (resume_required since {flow.utc_stamp(1797840000)}) {url}',detail)
        self.assertIn('hosted-retry --resume',detail)

class RefusalPassThroughTests(unittest.TestCase):
    """A publisher's refusal reaches the lead as its own code and the variable it names, never a value."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.state=self.root/'state';self.state.mkdir()
        self.c=SimpleNamespace(root=self.root,main=self.root,state=self.state,release=ROOT,delivery='APP-1',
            flow_raw={'cleanup':{'archive':str(self.root/'archives')}},shelf=SimpleNamespace(json=lambda name:None))
        self.module=flow.hosted_module(ROOT)
    def call(self,returncode,stdout):
        done=subprocess.CompletedProcess([],returncode,stdout=stdout,stderr='')
        with mock.patch.object(flow,'hosted_files',return_value=(self.module,CFG['hosted'],self.root/'views.json',self.root/'binding.json')), \
             mock.patch.object(flow,'run',return_value=done):
            return flow.hosted_call(self.c,'start',self.state,'APP-1')
    def test_a_refusal_in_the_publishers_safe_set_passes_through_with_its_variable_and_nothing_else_does(self):
        value='first-half second-half-0123456789'
        for returncode,stdout,answer in (
                (1,json.dumps({'error':'secret_unbounded','name':'SECRET_FIXTURE'}),{'state':'failed','code':'secret_unbounded','name':'SECRET_FIXTURE'}),
                (1,json.dumps({'error':'secret_unbounded'}),{'state':'failed','code':'secret_unbounded'}),
                # A name that is no variable name is not carried: nothing from the publisher but a name and a code is.
                (1,json.dumps({'error':'secret_unbounded','name':value}),{'state':'failed','code':'secret_unbounded'}),
                (1,json.dumps({'error':'made_up_code','name':'SECRET_FIXTURE'}),{'state':'failed','code':'publisher_unavailable'}),
                (1,json.dumps(['not','a','dict']),{'state':'failed','code':'publisher_unavailable'}),
                (1,'not json',{'state':'failed','code':'publisher_unavailable'}),
                # A name past 200 characters is no variable name this carries.
                (1,json.dumps({'error':'secret_unbounded','name':'N'*201}),{'state':'failed','code':'secret_unbounded'}),
                (1,json.dumps({'error':'secret_unbounded','name':'N'*200}),{'state':'failed','code':'secret_unbounded','name':'N'*200}),
                # A zero exit whose answer is no object is unavailable too.
                (0,json.dumps(['a']),{'state':'failed','code':'publisher_unavailable'}),
                (0,json.dumps({'state':'current'}),{'state':'current'})):
            with self.subTest(stdout=stdout):
                said=self.call(returncode,stdout)
                self.assertEqual(said,answer)
                self.assertTrue(all(part not in json.dumps(said) for part in value.split()))
    def test_the_lead_is_told_which_variable_to_fix(self):
        self.assertEqual(flow.hosted_refused_line({'state':'failed','code':'secret_unbounded','name':'SECRET_FIXTURE'}),
                         "hosted: refused secret_unbounded: fix SECRET_FIXTURE, which the hosted publisher refuses as it is")
        for answer in ({'state':'failed','code':'publisher_unavailable'},{'state':'current'},{'state':'current','name':'X'},None):
            with self.subTest(answer=answer):self.assertIsNone(flow.hosted_refused_line(answer))
    def test_lead_run_resume_says_which_variable_to_fix(self):
        (self.state/'state.json').write_text(json.dumps(render.review_state.initial_state('Refused')))
        (self.state/'journal.jsonl').write_text('')
        refused={'state':'failed','code':'secret_unbounded','name':'SECRET_FIXTURE'}
        with mock.patch.object(flow,'cfg',return_value=self.c),mock.patch.object(flow,'require_no_base_move'), \
             mock.patch.object(flow,'require_node'),mock.patch.object(flow,'record_session'),mock.patch.object(flow,'stop_orphans',return_value=[]), \
             mock.patch.object(flow,'start_hosted',return_value=refused) as start,mock.patch.object(flow,'start_supervisor',return_value='http://127.0.0.1:1'), \
             mock.patch.object(flow,'live_fallback',return_value=''),mock.patch.object(flow,'listener_words',return_value=''), \
             mock.patch.object(flow,'load_state',return_value={'journal':[]}),mock.patch.object(flow,'kept_close',return_value=None), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            flow.lead_run(SimpleNamespace(resume=True,once=False))
        start.assert_called_once_with(self.c,resume=True)
        self.assertIn('hosted: refused secret_unbounded: fix SECRET_FIXTURE, which the hosted publisher refuses as it is',
                      printed.getvalue().splitlines())
    def test_hosted_retry_prints_the_refusal_with_its_variable(self):
        with mock.patch.object(flow,'cfg',return_value=self.c), \
             mock.patch.object(flow,'hosted_files',return_value=(self.module,CFG['hosted'],self.root/'views.json',self.root/'binding.json')), \
             mock.patch.object(flow,'run',return_value=subprocess.CompletedProcess([],1,stdout=json.dumps({'error':'secret_unbounded','name':'SECRET_FIXTURE'}),stderr='')), \
             contextlib.redirect_stdout(io.StringIO()) as printed:
            flow.hosted_retry(SimpleNamespace(archive=None,resume=False,pending=False))
        self.assertEqual(json.loads(printed.getvalue()),{'state':'failed','code':'secret_unbounded','name':'SECRET_FIXTURE'})
    def test_a_watcher_halted_on_a_secret_holding_whitespace_logs_the_code_and_its_variable(self):
        intake=SecretIntakeTests('watch');intake.setUp();self.addCleanup(intake.doCleanups)
        secret='first-half second-half-0123456789'
        api=intake.watch(secret)
        self.assertEqual(api.calls,[])
        said=(intake.state/hosted.WATCH_LOG).read_text()
        self.assertEqual([{k:v for k,v in json.loads(line).items() if k!='at'} for line in said.splitlines()],
                         [{'code':'secret_unbounded','transient':False,'name':'SECRET_FIXTURE'}])
        self.assertTrue(all(part not in said for part in secret.split()))

if __name__=='__main__':unittest.main()
