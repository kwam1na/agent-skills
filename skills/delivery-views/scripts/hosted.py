#!/usr/bin/env python3
"""Owned, data-only delivery publisher. Standard library; no tracker publisher calls.

start/status/retry/stop are the lifecycle seam; collect and watch are private
bounded child operations. Local sidecars never hold credentials. Only the
transport process receives the configured bearer. An expired delivery session needs
explicit retry --resume; a program hub's watcher resumes its own expired session. An
owner fenced by another owner never reacquires automatically.
"""
from __future__ import annotations
import argparse
import base64
import contextlib
import copy
import fcntl
import hashlib
import http.client
import json
import os
import random
import re
import secrets
import shlex
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import importlib
import views_common as views


class Imported:
    """A module imported when first used, so a child that never uses it never pays for it: a request child sends bytes
    and reads an answer, and compiling the page's renderer for it cost each one more than all its other work. Setting
    or deleting an attribute sets or deletes the module's own, as a patch of the module expects."""
    def __init__(self,name):object.__setattr__(self,'_name',name)
    def _module(self):return importlib.import_module(object.__getattribute__(self,'_name'))
    def __getattr__(self,name):return getattr(self._module(),name)
    def __setattr__(self,name,value):setattr(self._module(),name,value)
    def __delattr__(self,name):delattr(self._module(),name)


public=Imported('public_projection')
render=Imported('render')

PROTOCOL = 'hosted-delivery-api/1'
RENDERER = 'delivery-line-map/3'
# A program hub's cut: its own renderer, which a viewer without the program type refuses as unsupported.
PROGRAM_RENDERER = 'program-hub/1'
PROGRAM_KEY_PREFIX = 'program.'
PROGRAM_DOCUMENT = 'program.json'
PROGRAM_CAPTURE_SECONDS = 300
# The program hub a member's record links up to, left beside the record by the hub's own publisher.
PROGRAM_LINK = 'hosted-program.json'
# What a link may carry beside the hub: the member's neighbours in the program's table, and every member.
PROGRAM_STEPS = frozenset({'previous','next','members'})
# A member's watcher publishes its program's hub when the hub's own watcher isn't running, at most this often.
HUB_KICK_SECONDS = 60
HUB_LOG = 'hosted-hub.log'
# Every watcher's failed attempts, one line each, beside the record it watches; the latest copy and the mirror leave it.
WATCH_LOG = 'hosted-watch.log'
IDENTITY = 'hosted-identity.json'
STATUS = 'hosted-status.json'
OWNER = 'hosted-owner.json'
# The watcher a start launched, in the owner's shape, known before it takes the lock.
STARTING = 'hosted-starting.json'
LOCK = 'hosted-owner.lock'
CONTROL = 'hosted-control.lock'
PENDING_PREFIX = 'hosted-pending-'
RETRY = 'hosted-retry.json'
TERMINAL = 'hosted-terminal.json'
TERMINAL_NOTICE_PREFIX = 'hosted-terminal-notice-'
TERMINAL_BODY_PREFIX = 'hosted-terminal-body-'
FINAL_RETRY_SECONDS = 600
# How long a start waits for its watcher to take the lock: a loaded machine needs many times an idle one's moment.
OWNER_START_SECONDS = 30
HEX = re.compile(r'^[a-f0-9]{64}$')
KEY = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
CAPTURE_SECONDS, UPLOAD_SECONDS = 60, 30
DEBOUNCE, MAX_DEFERRAL, CONFIRM_SECONDS = 2, 10, 30
MAX_RESPONSE = 64 * 1024
CHILDREN = set()
CANCELLED = threading.Event()
PS_ENV = {key:value for key,value in os.environ.items() if key in ('PATH','HOME')
          and not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',value)} | {'LC_ALL':'C','TZ':'UTC'}
ERRORS = frozenset(('invalid_identifier invalid_sequence invalid_envelope invalid_json invalid_projection unauthorized '
 'not_found method_not_allowed lease_held resume_required writer_fenced lease_expired sequence_conflict '
 'sequence_superseded confirmation_conflict body_too_large unsupported_content_type unsupported_encoding '
 'unsupported_renderer digest_mismatch temporarily_unavailable').split())
SAFE_ERRORS = ERRORS | frozenset(('sidecar_unsafe sidecar_unreadable sidecar_oversize sidecar_missing sidecar_corrupt '
 'owner_lock_unsafe owner_busy origin_invalid credential_invalid identity_corrupt operation_invalid redirect_refused '
 'transport_timeout response_oversize response_invalid remote_error transport receipt_invalid session_invalid '
 'delivery_key_invalid identity_missing identity_mismatch session_regressed receipt_regressed receipt_conflict '
 'source_unavailable source_path capture_deadline source_invalid source_changed owner_identity_mismatch '
 'secret_unbounded owner_stop_timeout status_corrupt source_missing retry_corrupt owner_start_failed owner_start_timeout '
 'not_configured request_oversize configuration_or_source_invalid confirmation_invalid receipt_mismatch configuration_changed sequence_reconcile '
 'terminal_corrupt terminal_unfinished terminal_source_changed terminal_expired final_publication_pending owner_elsewhere').split())
# A projection refusal names its own bounded code, never the refused value, so a status can say which rule refused a cut.
PROJECTION_ERRORS = frozenset(('snapshot.byte_bound snapshot.configured_secret snapshot.const snapshot.credential_field '
 'snapshot.duplicate snapshot.enum snapshot.json snapshot.key snapshot.list_bound snapshot.number_bound '
 'snapshot.object_bound snapshot.pattern snapshot.schema snapshot.structure snapshot.text_bound '
 'snapshot.type snapshot.unknown_field snapshot.unsafe_link '
 'source.byte_bound source.changed source.deadline source.path').split())
SAFE_ERRORS |= PROJECTION_ERRORS

class PublishError(RuntimeError):
    def __init__(self, code, *, transient=False, name=None):
        # `name` is a configuration name the refusal is about, never a value.
        self.code, self.transient, self.name = code, transient, name
        super().__init__(code)


def configured_secrets(config):
    """The configured secret values set in the environment. One holding whitespace is refused by its name: the bounded
    cut drops a whitespace-free run whole, so only a secret with no whitespace can never be kept in part."""
    values=[]
    # A validated config always lists scrubEnv; one built by hand may not, and the token is gathered all the same.
    for name in sorted(set(config.get('scrubEnv') or ())|{config['hosted']['tokenEnv']}):
        value=os.environ.get(name)
        if not value:continue
        if any(character.isspace() for character in value):raise PublishError('secret_unbounded',name=name)
        values.append(value)
    return tuple(values)


def refused(error):
    """A retried source refusal, named by the projection's own code where it has a known one."""
    code=str(error) if isinstance(error,public.ProjectionError) else None
    return PublishError(code if code in PROJECTION_ERRORS else 'source_unavailable',transient=True)


def integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**53-1


def regular(path: Path, limit=MAX_RESPONSE, keyed=False):
    """A bounded fixed sidecar, with no symlink following. `keyed` makes it `(key, data)`, the key taken with `fstat` on
    the descriptor before the read (see `Kept`), and `(None, None)` for a file that isn't there."""
    if path.is_symlink(): raise PublishError('sidecar_unsafe')
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
            taken = os.fstat(stream.fileno())
            data = stream.read(limit+1)
    except FileNotFoundError:
        return (None, None) if keyed else None
    except OSError:
        raise PublishError('sidecar_unreadable',transient=True) from None
    if len(data)>limit: raise PublishError('sidecar_oversize')
    return ((taken.st_ino, taken.st_mtime_ns, taken.st_size), data) if keyed else data


def read_json(path, *, optional=False, kept=None):
    """A sidecar's object; with `kept`, read only when the file's key changed since `kept` last read it."""
    value=json_object(regular(path)) if kept is None else kept.derive(('json',str(path)),[path],MAX_RESPONSE,lambda data:json_object(data[0]))
    if value is None and not optional:raise PublishError('sidecar_missing')
    return value


def json_object(raw):
    if raw is None:return None
    try:
        value=json.loads(raw)
        if not isinstance(value,dict):raise PublishError('sidecar_corrupt')
        return value
    except (ValueError, UnicodeError, RecursionError):raise PublishError('sidecar_corrupt') from None


class Kept:
    """The files a watcher reads on every pass, kept between passes and read again only when one changed.

    A file's bytes are kept under its key, `(st_ino, st_mtime_ns, st_size)`, taken with `fstat` on the descriptor they
    are read from, before the read, so a key never names a newer file than the bytes it keeps. Each pass takes the key
    again with `lstat`, which reads nothing, and reads the file only when it differs: the record's writers replace the
    state and the sidecars and append to the journal, so every write changes it. What is worked out from the files is
    kept under their keys too, and handed out as a copy, so no caller sees what another changed. One watcher's monitor
    thread shares it with the main loop."""
    def __init__(self):self.files={};self.derived={};self.guard=threading.RLock()
    def data(self,path,limit):
        """`(key, bytes)` of the file at `path`, or `(None, None)` when there is none, refused as `regular` refuses it."""
        path=Path(path)
        with self.guard:
            try:seen=os.lstat(path)
            except FileNotFoundError:seen=None
            except OSError:raise PublishError('sidecar_unreadable',transient=True) from None
            held=self.files.get(path)
            # An absent file is asked for each time, as `regular` asks: nothing is kept of it. A link never has the
            # kept file's key, so `regular` refuses it, as it refuses any.
            if held is not None and seen is not None and held[0]==(seen.st_ino,seen.st_mtime_ns,seen.st_size):return held
            held=regular(path,limit,True)
            if held[0] is None:self.files.pop(path,None)
            else:self.files[path]=held
            return held
    def kept(self,name,paths,limit,make):
        """`make(datas)` for the files at `paths`, worked out again only when any of their keys changed: the kept value
        itself, for a caller that only reads it. A refusal is never kept: the next pass works it out again."""
        with self.guard:
            held=[self.data(path,limit) for path in paths]
            keys=tuple(key for key,_ in held)
            prior=self.derived.get(name)
            if prior is None or prior[0]!=keys:
                prior=(keys,make([data for _,data in held]));self.derived[name]=prior
            return prior[1]
    def derive(self,name,paths,limit,make):
        """A copy of what `kept` keeps, which its caller may change."""
        with self.guard:return copy.deepcopy(self.kept(name,paths,limit,make))
    def record(self,directory):
        """The record in `directory` as `record_document` reads it: the kept parse itself, for a caller that only reads it."""
        return self.kept(('record',str(directory)),[directory/'state.json',directory/'journal.jsonl'],public.MAX_SOURCE_BYTES,
                         lambda data:parsed_record(*data))
    def finished(self,directory):
        """`finished_entry` of the record in `directory`, worked out from the kept parse and kept under the record's
        keys: worked out again only when the state or the journal changed."""
        return self.kept(('finished',str(directory)),[directory/'state.json',directory/'journal.jsonl'],public.MAX_SOURCE_BYTES,
                         lambda data:finished_entry(self.record(directory)))


# Each running watcher's Kept, by the record folder it watches: `selected_files` reads the state and the journal through
# it when its folder is watched here.
KEPT={}


@contextlib.contextmanager
def watching(directory,kept):
    KEPT[str(directory)]=kept
    try:yield kept
    finally:
        if KEPT.get(str(directory)) is kept:del KEPT[str(directory)]


def atomic(path, value, *, exclusive=False):
    data = value if isinstance(value, bytes) else public.encode(value)
    if path.is_symlink():raise PublishError('sidecar_unsafe')
    descriptor, name = tempfile.mkstemp(prefix='.hosted-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        if exclusive:
            try:os.link(name,path)
            except FileExistsError:return False
        else:os.replace(name, path)
        folder=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(folder)
        finally:os.close(folder)
        return True
    finally:
        with contextlib.suppress(FileNotFoundError):os.unlink(name)


@contextlib.contextmanager
def lock(path, *, blocking=True, timeout=None):
    try:descriptor=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    except OSError:raise PublishError('owner_lock_unsafe') from None
    try:
        deadline=None if timeout is None else time.monotonic()+max(0,timeout)
        while True:
            try:
                fcntl.flock(descriptor,fcntl.LOCK_EX | (0 if blocking and deadline is None else fcntl.LOCK_NB))
                break
            except BlockingIOError:
                if not blocking or deadline is not None and time.monotonic()>=deadline:
                    raise PublishError('owner_busy',transient=True) from None
                time.sleep(min(.02,max(0,deadline-time.monotonic())))
        yield
    finally:os.close(descriptor)


def locked(path):
    try:
        with lock(path,blocking=False):return False
    except PublishError as error:
        if error.code=='owner_busy':return True
        raise


class Transport:
    def __init__(self, origin, repository, public_id, token, *, allow_loopback=False):
        # The HTTP exception is injectable only in fixture code, never config or CLI.
        parts=urlsplit(origin)
        if not isinstance(repository,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}',repository):raise PublishError('origin_invalid')
        if allow_loopback and parts.scheme=='http' and parts.hostname=='127.0.0.1' and parts.port:
            if parts.path or parts.query or parts.fragment or parts.username or parts.password:
                raise PublishError('origin_invalid')
        else:
            try:views.validate_config({'spec':views.CONFIG_SPEC,'hosted':{'origin':origin,'repositoryId':repository,'tokenEnv':'TOKEN'}})
            except views.ConfigError:raise PublishError('origin_invalid') from None
        if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',token or ''):raise PublishError('credential_invalid')
        if not HEX.fullmatch(public_id):raise PublishError('identity_corrupt')
        self.parts,self.repository,self.public_id,self.token=parts,repository,public_id,token
    def __call__(self,method,operation,body=None,headers=None):
        if operation not in ('session','status','snapshots','confirm'):raise PublishError('operation_invalid')
        started=time.monotonic()
        connection = (http.client.HTTPSConnection(self.parts.hostname,self.parts.port or 443,
                      timeout=UPLOAD_SECONDS,context=ssl.create_default_context()) if self.parts.scheme=='https'
                      else http.client.HTTPConnection(self.parts.hostname,self.parts.port,timeout=UPLOAD_SECONDS))
        request_headers={'Authorization':'Bearer '+self.token,'Accept':'application/json'}
        if body is not None:request_headers['Content-Type']='application/json'
        request_headers.update(headers or {})
        try:
            path=f'/api/v1/repos/{self.repository}/deliveries/{self.public_id}/{operation}'
            connection.request(method,path,body=body,headers=request_headers)
            response=connection.getresponse()
            if 300<=response.status<400:raise PublishError('redirect_refused')
            data=bytearray()
            while True:
                remaining=UPLOAD_SECONDS-(time.monotonic()-started)
                if remaining<=0:raise PublishError('transport_timeout',transient=True)
                if connection.sock:connection.sock.settimeout(remaining)
                chunk=response.read1(min(4096,MAX_RESPONSE+1-len(data)))
                if not chunk:break
                data.extend(chunk)
                if len(data)>MAX_RESPONSE:raise PublishError('response_oversize')
            try:answer=json.loads(data)
            except (ValueError,UnicodeError,RecursionError):raise PublishError('response_invalid',transient=response.status>=500) from None
            if response.status!=200:
                code=answer.get('error') if isinstance(answer,dict) else None
                if code not in ERRORS:code='remote_error'
                raise PublishError(code,transient=response.status in (429,500,502,503,504))
            if response.getheader('Content-Type','').split(';')[0]!='application/json':raise PublishError('response_invalid')
            return answer
        except (OSError,http.client.HTTPException,TimeoutError):
            raise PublishError('transport',transient=True) from None
        finally:connection.close()


def receipt(value,renderer=RENDERER):
    fields={'protocolVersion','rendererVersion','epoch','sequence','digest','sourceFingerprint','publishedAt','sourceConfirmedAt'}
    if (not isinstance(value,dict) or set(value)!=fields or value['protocolVersion']!=PROTOCOL
        or value['rendererVersion']!=renderer or not integer(value['epoch'],1) or not integer(value['sequence'],1)
        or not all(isinstance(value[k],str) and HEX.fullmatch(value[k]) for k in ('digest','sourceFingerprint'))
        or not all(integer(value[k]) for k in ('publishedAt','sourceConfirmedAt'))):raise PublishError('receipt_invalid')
    return copy.deepcopy(value)


def session(value,renderer=RENDERER):
    fields={'protocolVersion','deliveryKey','ownerId','epoch','sequence','leaseUntil','receipt'}
    if (not isinstance(value,dict) or set(value)!=fields or value['protocolVersion']!=PROTOCOL
        or not isinstance(value['deliveryKey'],str) or not KEY.fullmatch(value['deliveryKey'])
        or not isinstance(value['ownerId'],str) or not HEX.fullmatch(value['ownerId'])
        or not integer(value['epoch'],1) or not integer(value['sequence']) or not integer(value['leaseUntil'])):
        raise PublishError('session_invalid')
    if value['receipt'] is not None:
        entry=receipt(value['receipt'],renderer)
        if entry['epoch']>value['epoch'] or entry['epoch']==value['epoch'] and entry['sequence']>value['sequence']:
            raise PublishError('session_invalid')
        if value['sequence']>0 and (entry['epoch'],entry['sequence'])!=(value['epoch'],value['sequence']):raise PublishError('session_invalid')
    elif value['sequence']>0:raise PublishError('session_invalid')
    return value


def kind_of(key):
    """What a key publishes: a program's hub is published under `program.<folder>`, which no delivery key takes."""
    return 'program' if isinstance(key,str) and key.startswith(PROGRAM_KEY_PREFIX) else 'delivery'


class Publisher:
    """One local owner. Caller holds LOCK for every mutation and network step. `kind` is what it publishes: a
    delivery's line map, or a program's hub, which has its own renderer and its own snapshot contract."""
    def __init__(self,state,config,key,api=None,*,secret_values=(),alive=lambda:True,kind=None,may_resume=lambda:False):
        self.state,self.config,self.key,self.api,self.secrets=state,config,key,api,tuple(secret_values)
        # Whether this delivery's lapsed lease is its own to resume: its watcher asks the record's seat.
        self.alive,self.may_resume=alive,may_resume
        # The digest of the last cut `step` validated.
        self.validated=None
        # `(value, bytes)` of a cut whose bytes its caller already holds: handed back as that same value, it isn't
        # encoded again.
        self.encoded=None
        kind=kind_of(key) if kind is None else kind
        if kind not in ('delivery','program'):raise PublishError('kind_invalid')
        self.kind=kind
        self.renderer=PROGRAM_RENDERER if kind=='program' else RENDERER
        # Found when first called: a request child, which never validates, never imports the projection.
        self.validate=lambda value,**given:(public.validate_program if kind=='program' else public.validate)(value,**given)
        if not isinstance(key,str) or not KEY.fullmatch(key):raise PublishError('delivery_key_invalid')
        try:self.identity=read_json(state/IDENTITY,optional=True)
        except PublishError:raise PublishError('identity_corrupt') from None
        if self.identity is None:
            # A status/pending without its identity is not permission to create another public link.
            if any((state/name).exists() for name in (STATUS,OWNER)) or next(state.glob(PENDING_PREFIX+'*.json'),None):raise PublishError('identity_missing')
            self.identity={'spec':'hosted-delivery-identity/1','origin':config['origin'],'repositoryId':config['repositoryId'],
                'deliveryKey':key,'publicId':secrets.token_hex(32),'ownerId':secrets.token_hex(32),
                'epoch':None,'sequence':0,'receipt':None,'pending':None,'sessionRequest':None}
            self.save()
        self.check_identity()
    def check_identity(self):
        d=self.identity
        fields={'spec','origin','repositoryId','deliveryKey','publicId','ownerId','epoch','sequence','receipt','pending','sessionRequest'}
        if (not isinstance(d,dict) or set(d)!=fields or d['spec']!='hosted-delivery-identity/1'
            or not all(isinstance(d[k],str) and HEX.fullmatch(d[k]) for k in ('publicId','ownerId'))
            or d['epoch'] is not None and not integer(d['epoch'],1) or not integer(d['sequence'])):
            raise PublishError('identity_corrupt')
        if (d['origin'],d['repositoryId'],d['deliveryKey'])!=(self.config['origin'],self.config['repositoryId'],self.key):
            raise PublishError('identity_mismatch')
        if d['epoch'] is None and (d['sequence']!=0 or d['receipt'] is not None or d['pending'] is not None):raise PublishError('identity_corrupt')
        try:
            if d['receipt'] is not None:
                r=receipt(d['receipt'],self.renderer)
                if r['epoch']>d['epoch'] or r['epoch']==d['epoch'] and r['sequence']>d['sequence']:raise ValueError()
            if d['pending'] is not None:
                p=d['pending']
                if set(p)!={'epoch','sequence','digest','sourceFingerprint'} or not integer(p['epoch'],1) or not integer(p['sequence'],1):raise ValueError()
                if any(not isinstance(p[k],str) or not HEX.fullmatch(p[k]) for k in ('digest','sourceFingerprint')):raise ValueError()
                data=regular(self.pending_path(p['digest']),public.MAX_BYTES)
                if data is None or hashlib.sha256(data).hexdigest()!=p['digest']:raise ValueError()
                payload=json.loads(data);self.validate(payload,secret_values=self.secrets)
                if payload['sourceFingerprint']!=p['sourceFingerprint']:raise ValueError()
            request=d['sessionRequest']
            if request is not None:
                if not isinstance(request,dict):raise ValueError()
                expected={'mode','deliveryKey','ownerId'} | ({'epoch'} if request.get('mode')=='resume' else set())
                if (set(request)!=expected or request['mode'] not in ('acquire','resume')
                    or request['ownerId']!=d['ownerId'] or request['deliveryKey']!=self.key
                    or request['mode']=='resume' and request['epoch']!=d['epoch']):raise ValueError()
        except (TypeError,KeyError,ValueError,public.ProjectionError,PublishError):raise PublishError('identity_corrupt') from None
    def save(self):self.guard();atomic(self.state/IDENTITY,self.identity)
    def pending_path(self,digest):return self.state/(PENDING_PREFIX+digest+'.json')
    def guard(self):
        if not self.alive():raise PublishError('source_missing')
    def request(self,*args):
        self.guard()
        try:answer=self.api(*args)
        except PublishError:
            self.guard();raise
        self.guard();return answer
    def commit_request(self,*args):
        try:return self.request(*args)
        except PublishError as error:
            if error.code in ('sequence_conflict','sequence_superseded','confirmation_conflict'):
                # A surviving old request may have won an ambiguous race. Read
                # the committed pointer before allocating the next sequence;
                # never retry a conflicting body at an already-used sequence.
                self.reconcile()
                raise PublishError('sequence_reconcile',transient=True) from None
            if error.code in ('writer_fenced','lease_expired'):
                self.reconcile()  # no implicit resume or acquisition at a known epoch
            raise
    def adopt(self,remote):
        remote=session(remote,self.renderer);d=self.identity
        if remote['ownerId']!=d['ownerId'] or remote['deliveryKey']!=self.key:raise PublishError('writer_fenced')
        request=d['sessionRequest']
        allowed=(remote['epoch']==d['epoch'] or request is not None and
                 (request['mode']=='acquire' and remote['epoch']==1 or request['mode']=='resume' and remote['epoch']==request['epoch']+1))
        if not allowed:raise PublishError('writer_fenced')
        if remote['epoch']==d['epoch'] and remote['sequence']<d['sequence']:raise PublishError('session_regressed')
        d['epoch'],d['sequence']=remote['epoch'],remote['sequence']
        if remote['receipt'] is not None:
            new=receipt(remote['receipt'],self.renderer);old=d['receipt']
            if old is not None and (new['epoch'],new['sequence'])<(old['epoch'],old['sequence']):raise PublishError('receipt_regressed')
            if old is not None and (new['epoch'],new['sequence'])==(old['epoch'],old['sequence']) and new!=old:raise PublishError('receipt_conflict')
            d['receipt']=new
            p=d['pending']
            if p and all(new[k]==p[k] for k in ('epoch','sequence','digest','sourceFingerprint')):d['pending']=None
        d['sessionRequest']=None
        self.save()
        return remote
    def reconcile(self,*,resume=False):
        d=self.identity
        try:remote=self.request('GET','status')
        except PublishError as error:
            if error.code!='not_found' or d['epoch'] is not None:raise
            request={'mode':'acquire','deliveryKey':self.key,'ownerId':d['ownerId']}
            d['sessionRequest']=request;self.save()
            remote=self.request('POST','session',public.encode(request))
        remote=self.adopt(remote)
        if remote['leaseUntil']<=int(time.time()*1000):
            # A hub's lease that lapsed while its own owner held it, as a viewer redeploy or outage leaves it, is
            # resumed by its watcher: a hub has one publisher, and adopt() has already refused any other owner.
            # A delivery's is too while its seat publishes it; a seat that passed delivery on never takes it back, and
            # needs `retry --resume`.
            if not resume and self.kind!='program' and not self.may_resume():raise PublishError('resume_required')
            request={'mode':'resume','deliveryKey':self.key,'ownerId':d['ownerId'],'epoch':d['epoch']}
            d['sessionRequest']=request;self.save()
            remote=self.adopt(self.request('POST','session',public.encode(request)))
        return remote
    def step(self,collect,*,resume=False):
        self.check_identity()
        self.reconcile(resume=resume)
        # Reconciliation alone never confirms a source. Even a durable pending
        # body is re-collected before any snapshot/confirmation request.
        self.guard()
        try:
            value=collect()
            data=self.encoded[1] if self.encoded is not None and self.encoded[0] is value else public.encode(value)
            digest=hashlib.sha256(data).hexdigest()
            # The same bytes validate as they did, under this publisher's secrets: a confirmation over a reused cut
            # isn't validated again.
            if self.validated!=digest:
                self.validate(value,secret_values=self.secrets);self.validated=digest
        except (public.ProjectionError,views.ConfigError,views.RunUnavailable,OSError,ValueError) as error:
            raise refused(error) from None
        self.guard()
        d=self.identity
        previous=d['receipt']
        headers={'X-Writer-Epoch':str(d['epoch']),'X-Renderer-Version':self.renderer}
        if previous and previous['epoch']==d['epoch'] and previous['digest']==digest:
            headers.update({'X-Snapshot-Sequence':str(previous['sequence']),'X-Snapshot-Digest':digest})
            answer=self.commit_request('POST','confirm',public.encode({'sourceFingerprint':value['sourceFingerprint']}),headers)
            if (not isinstance(answer,dict) or set(answer)!={'protocolVersion','sourceConfirmedAt','leaseUntil','receipt'}
                or answer['protocolVersion']!=PROTOCOL or not integer(answer['sourceConfirmedAt']) or not integer(answer['leaseUntil'])
                or receipt(answer['receipt'],self.renderer)!=previous):raise PublishError('confirmation_invalid')
            return {'state':'current','sourceConfirmedAt':answer['sourceConfirmedAt'],'receipt':previous}
        p=d['pending']
        if not p or p['epoch']!=d['epoch'] or p['digest']!=digest or p['sequence']<=d['sequence']:
            p={'epoch':d['epoch'],'sequence':d['sequence']+1,'digest':digest,'sourceFingerprint':value['sourceFingerprint']}
            path=self.pending_path(digest)
            existing=regular(path,public.MAX_BYTES)
            if existing is not None and existing!=data:raise PublishError('identity_corrupt')
            if existing is None:atomic(path,data)
            d['pending']=p;self.save()
        write_status(self.state,{'spec':'hosted-delivery-status/1','state':'pending'})
        headers.update({'X-Snapshot-Sequence':str(p['sequence']),'X-Snapshot-Digest':digest})
        accepted=receipt(self.commit_request('POST','snapshots',data,headers),self.renderer)
        if not all(accepted[k]==p[k] for k in p):raise PublishError('receipt_mismatch')
        d['sequence']=accepted['sequence'];d['receipt']=accepted;d['pending']=None;self.save()
        with contextlib.suppress(FileNotFoundError):self.pending_path(digest).unlink()
        return {'state':'current','sourceConfirmedAt':accepted['sourceConfirmedAt'],'receipt':accepted}


def finished_entry(document):
    closed=None
    for row in document.get('journal',[]):
        if row.get('kind')=='delivery.closed':closed=row.get('id')
        elif row.get('kind') in ('lane.assigned','candidate.handed','check.started'):closed=None
    marks=document.get('state',{}).get('meta',{}).get('closing',{})
    return closed if integer(closed,1) and all(isinstance(marks.get(name),dict) and marks[name].get('entry')==closed
                                            for name in ('started','finished')) else None


def record_document(directory):
    return parsed_record(regular(directory/'state.json',public.MAX_SOURCE_BYTES),regular(directory/'journal.jsonl',public.MAX_SOURCE_BYTES))


def parsed_record(state,journal):
    if state is None or journal is None:raise PublishError('source_missing')
    try:return {'state':json.loads(state),'journal':[json.loads(line) for line in journal.splitlines() if line.strip()]}
    except (ValueError,UnicodeError,RecursionError):raise PublishError('source_invalid') from None


def record_digest(document):
    return hashlib.sha256(public.encode({'state':document['state'],'journal':document['journal']})).hexdigest()


def terminal_source(intent,approved_root):
    if approved_root is None:raise PublishError('source_path')
    root=Path(approved_root).resolve(strict=True)
    relative=Path(intent['source'])
    if relative.is_absolute() or '..' in relative.parts or '\\' in str(relative):raise PublishError('source_path')
    source=(root/relative).resolve()
    if not source.is_relative_to(root) or not source.is_dir():raise PublishError('source_path')
    return source


def terminal_shape(value):
    fields={'spec','entry','source','recordDigest','requestedAt','retryUntil','state','digest','sourceFingerprint'}
    if (set(value)!=fields or value['spec']!='hosted-terminal/1' or not integer(value['entry'],1)
        or not isinstance(value['source'],str) or len(value['source'])>1000
        or not isinstance(value['recordDigest'],str) or not HEX.fullmatch(value['recordDigest'])
        or not integer(value['requestedAt']) or not integer(value['retryUntil'])
        or not 0<=value['retryUntil']-value['requestedAt']<=FINAL_RETRY_SECONDS*1000
        or value['state'] not in ('capture-pending','publication-pending','published','final-publication-pending','superseded')
        or any(value[k] is not None and (not isinstance(value[k],str) or not HEX.fullmatch(value[k]))
               for k in ('digest','sourceFingerprint'))
        or (value['digest'] is None)!=(value['sourceFingerprint'] is None)):
        raise PublishError('terminal_corrupt')
    relative=Path(value['source'])
    if relative.is_absolute() or '..' in relative.parts or '\\' in str(relative):raise PublishError('source_path')
    return value


def notice_shape(value):
    terminal_shape(value)
    if value['state']!='capture-pending' or value['digest'] is not None:
        raise PublishError('terminal_corrupt')
    return value


def terminal_record(directory,kept=None):
    """Select one current cut; immutable notices never replace acknowledged state.

    The finished journal entry names its notice directly. No orphan inventory,
    arbitrary paths or older reopened deliveries participate in selection.
    With `kept`, each file is read only when it changed since `kept` last read it.
    """
    value=read_json(directory/TERMINAL,optional=True,kept=kept)
    if value is not None:terminal_shape(value)
    if (directory/'state.json').is_file() and (directory/'journal.jsonl').is_file():
        entry=finished_entry(record_document(directory)) if kept is None else kept.finished(directory)
        if entry is not None:
            notice=read_json(directory/(TERMINAL_NOTICE_PREFIX+str(entry)+'.json'),optional=True,kept=kept)
            if notice is not None:
                notice_shape(notice)
                if notice['entry']!=entry:raise PublishError('terminal_corrupt')
                # A sidecar for the same entry stands: a record that changed after the notice is cut again from it.
                if value is None or value['entry']<entry:value=notice
    return value


def read_terminal(directory,approved_root,kept=None):
    value=terminal_record(directory,kept)
    if value is None:return None
    terminal_source(value,approved_root)
    return value

def request_terminal(directory,source,approved_root,entry,document,*,timeout=None):
    if finished_entry(document)!=entry:raise PublishError('terminal_unfinished')
    root=Path(approved_root).resolve(strict=True);source=Path(source).resolve(strict=True)
    if not source.is_relative_to(root):raise PublishError('source_path')
    prior=read_terminal(directory,root);digest=record_digest(document)
    if prior and prior['entry']==entry:
        if prior['recordDigest']==digest:return prior
        # The same finished entry with a record that changed since: a re-cut, which the watcher captures afresh.
        try:
            with lock(directory/CONTROL,timeout=timeout):
                current=read_terminal(directory,root)
                if current['entry']!=entry:raise PublishError('terminal_source_changed')
                atomic(directory/TERMINAL,recut(current,digest));return read_terminal(directory,root)
        except PublishError as error:
            if error.code!='owner_busy':raise
            return prior
    at=int(time.time()*1000)
    intent={'spec':'hosted-terminal/1','entry':entry,'source':str(source.relative_to(root)),
            'recordDigest':digest,'requestedAt':at,'retryUntil':at+FINAL_RETRY_SECONDS*1000,
            'state':'capture-pending','digest':None,'sourceFingerprint':None}
    notice_path=directory/(TERMINAL_NOTICE_PREFIX+str(entry)+'.json')
    # Publish-if-absent fixes the original deadline even when repeated close
    # commands race. CONTROL protects owner lifecycle, not this data-only signal.
    atomic(notice_path,intent,exclusive=True)
    notice=read_json(notice_path);notice_shape(notice)
    if notice['entry']!=entry or notice['recordDigest']!=digest:raise PublishError('terminal_source_changed')
    frozen=terminal_source(notice,root)
    atomic(frozen/TERMINAL,{**notice,'source':'.'},exclusive=True)
    # Materialize the ordinary sidecar when available; a live owner observes the
    # durable notice directly even while this lock is held by another command.
    try:
        with lock(directory/CONTROL,timeout=timeout):
            current=read_json(directory/TERMINAL,optional=True)
            if current is not None:
                terminal_shape(current)
                if current['entry']==entry and current['recordDigest']==digest:return current
                if current['entry']>=entry:raise PublishError('terminal_source_changed')
            atomic(directory/TERMINAL,notice)
    except PublishError as error:
        if error.code!='owner_busy':raise
    return notice


def recut(intent,digest):
    """`intent` cut again from a record whose digest is now `digest`: the same finished entry, captured afresh."""
    return {**intent,'recordDigest':digest,'digest':None,'sourceFingerprint':None,'state':'capture-pending'}


def mirror_hosted(source,destination,*,timeout=1):
    # Capture after acquiring the destination lock: a delayed older caller
    # must observe the latest acknowledged identity when it finally installs.
    with lock(destination/'hosted-mirror.lock',timeout=timeout):
        return mirror_locked(source,destination)


def mirror_locked(source,destination):
    """Copy only a coherent identity, referenced bodies and bounded status, never orphan inventory."""
    source,destination=Path(source),Path(destination)
    for _ in range(4):
        identity_raw=regular(source/IDENTITY)
        identity=json.loads(identity_raw) if identity_raw is not None else None
        bodies={}
        if identity_raw is not None:
            if not isinstance(identity,dict):raise PublishError('identity_corrupt')
            config={'origin':identity.get('origin'),'repositoryId':identity.get('repositoryId'),'tokenEnv':'ARCHIVE_TOKEN'}
            checked=views.validate_config({'spec':views.CONFIG_SPEC,'hosted':config})['hosted']
            Publisher(source,checked,identity.get('deliveryKey')).check_identity()
            status(source,checked,identity['deliveryKey'])
            pending=identity.get('pending')
            if pending:
                name=PENDING_PREFIX+pending['digest']+'.json';data=regular(source/name,public.MAX_BYTES)
                if data is None:
                    if regular(source/IDENTITY)!=identity_raw:continue
                    raise PublishError('identity_corrupt')
                bodies[name]=data
        terminal=terminal_record(source)
        if terminal:terminal_shape(terminal)
        if terminal and terminal.get('digest'):
            name=TERMINAL_BODY_PREFIX+terminal['digest']+'.json';data=regular(source/name,public.MAX_BYTES)
            if data is None or hashlib.sha256(data).hexdigest()!=terminal['digest']:raise PublishError('terminal_corrupt')
            public.validate(json.loads(data));bodies[name]=data
        status_raw=regular(source/STATUS)
        owner_raw=regular(source/OWNER)
        # The hub's link travels with the record, so a member closed after its hub was published captures its final
        # cut, from the archive, with the link it carried while live. Its collect checks it as it checks any link.
        link_raw=regular(source/PROGRAM_LINK)
        if owner_raw is not None and not owner_shape(json.loads(owner_raw)):raise PublishError('owner_identity_mismatch')
        if (regular(source/IDENTITY)!=identity_raw or terminal_record(source)!=terminal
            or regular(source/STATUS)!=status_raw or regular(source/PROGRAM_LINK)!=link_raw):continue
        for name,data in bodies.items():atomic(destination/name,data)
        if link_raw is not None:atomic(destination/PROGRAM_LINK,link_raw)
        if identity_raw is not None:atomic(destination/IDENTITY,identity_raw)
        if status_raw is not None:atomic(destination/STATUS,status_raw)
        if owner_raw is not None:atomic(destination/OWNER,owner_raw)
        if terminal:atomic(destination/TERMINAL,{**terminal,'source':'.'})
        return
    raise PublishError('source_changed',transient=True)


def steady(directory,read):
    """`read()`, again while the identity changes beneath it: a publish that lands between a reader's identity and the
    pending body it names removes that body, which is no corruption. A refusal of an identity that stands is raised."""
    for _ in range(4):
        before=regular(directory/IDENTITY)
        try:return read()
        except PublishError:
            if regular(directory/IDENTITY)==before:raise
    return read()


def archive_status(directory):
    return steady(directory,lambda:archive_status_once(directory))


def archive_status_once(directory):
    identity=read_json(directory/IDENTITY,optional=True)
    terminal=read_terminal(directory,directory)
    if identity is None:return {'state':'final-publication-pending' if terminal else 'unpublished'}
    config={'origin':identity.get('origin'),'repositoryId':identity.get('repositoryId'),'tokenEnv':'ARCHIVE_TOKEN'}
    checked=views.validate_config({'spec':views.CONFIG_SPEC,'hosted':config})['hosted']
    publisher=Publisher(directory,checked,identity.get('deliveryKey'))
    value=status(directory,checked,identity['deliveryKey'])
    accepted=publisher.identity['receipt']
    if terminal:
        # Pending only while the request says its final cut is owed and not published. One it says was published is
        # final where the viewer holds it, and otherwise owes nothing more: its status says where it stands.
        complete=(terminal['state']=='published' and accepted and accepted['digest']==terminal['digest']
                  and accepted['sourceFingerprint']==terminal['sourceFingerprint']
                  and finished_entry(record_document(directory))==terminal['entry'])
        if complete:value['state']='final-published'
        elif terminal['state'] in OWED:value['state']='final-publication-pending'
    elif (directory/'state.json').exists() and (directory/'journal.jsonl').exists():
        document=record_document(directory)
        if finished_entry(document) is not None:
            # Closed with no request: final once the viewer holds a cut of the record as it finished, which a receipt
            # published after the record's last write is. One published before that is still owed.
            value['state']='final-published' if accepted and accepted['publishedAt']>=finished_at(document) else 'final-publication-pending'
    return value


# A final cut a request owes and hasn't published.
OWED=('capture-pending','publication-pending','final-publication-pending')


def finished_at(document):
    """When the finished record was last written, in epoch milliseconds: its last entry, its close's finish mark and its
    state's own update, whichever came last. A record with none of them reads as never finished, so nothing is final."""
    meta=document['state'].get('meta',{})
    stamps=[(document['journal'] or [{}])[-1].get('at'),(meta.get('closing',{}).get('finished') or {}).get('at'),meta.get('updatedAt')]
    times=[render._milliseconds(stamp) for stamp in stamps]
    return max((at for at in times if at is not None),default=float('inf'))


def terminal_step(publisher,collect_terminal,approved_root,*,resume=False):
    directory=publisher.state;intent=read_terminal(directory,approved_root)
    if intent is None:raise PublishError('terminal_corrupt')
    source=terminal_source(intent,approved_root)
    document=record_document(source)
    # Only a changed finished entry, or a record that reopened, refuses: a later write beside the same close is a re-cut.
    if finished_entry(document)!=intent['entry']:raise PublishError('terminal_source_changed')
    if record_digest(document)!=intent['recordDigest']:
        intent=recut(intent,record_digest(document));atomic(directory/TERMINAL,intent)
    if int(time.time()*1000)>=intent['retryUntil']:
        intent['state']='final-publication-pending';atomic(directory/TERMINAL,intent)
        result={'state':'final-publication-pending','code':'final_publication_pending'}
        write_status(directory,{'spec':'hosted-delivery-status/1',**result});mirror_hosted(directory,source)
        return result
    try:
        frozen_before=intent['digest'] is not None
        if intent['digest'] is None:
            value=collect_terminal();public.validate(value,secret_values=publisher.secrets)
            if finished_entry(value['document'])!=intent['entry']:raise PublishError('terminal_unfinished')
            if record_digest(record_document(source))!=intent['recordDigest']:raise PublishError('source_changed',transient=True)
            data=public.encode(value);sha=hashlib.sha256(data).hexdigest()
            atomic(directory/(TERMINAL_BODY_PREFIX+sha+'.json'),data)
            intent.update(digest=sha,sourceFingerprint=value['sourceFingerprint'],state='publication-pending')
            atomic(directory/TERMINAL,intent)
        # A cut an earlier attempt froze that the viewer already holds is final, whatever the local pending state said:
        # nothing is sent again. A lapsed lease still lets reconcile adopt what the viewer holds.
        held=lapsed=None
        if frozen_before:
            try:publisher.reconcile(resume=resume)
            except PublishError as error:
                if error.code!='resume_required':raise
                lapsed=error
            held=publisher.identity['receipt']
        if held and held['digest']==intent['digest'] and held['sourceFingerprint']==intent['sourceFingerprint']:
            intent['state']='published';atomic(directory/TERMINAL,intent)
            result={'state':'final-published','sourceConfirmedAt':held['sourceConfirmedAt'],'receipt':held}
            write_status(directory,{'spec':'hosted-delivery-status/1',**result})
            return result
        if lapsed is not None:raise lapsed
        data=regular(directory/(TERMINAL_BODY_PREFIX+intent['digest']+'.json'),public.MAX_BYTES)
        if data is None or hashlib.sha256(data).hexdigest()!=intent['digest']:raise PublishError('terminal_corrupt')
        value=json.loads(data)
        previous=copy.deepcopy(publisher.identity)
        def frozen():
            accepted=publisher.identity['receipt']
            allowed={intent['digest']}
            for prior in (previous['receipt'],previous['pending']):
                if prior:allowed.add(prior['digest'])
            if accepted and accepted['digest'] not in allowed:
                raise PublishError('terminal_source_changed')
            return value
        result=publisher.step(frozen,resume=resume)
        accepted=publisher.identity['receipt']
        if accepted['digest']!=intent['digest'] or accepted['sourceFingerprint']!=intent['sourceFingerprint']:
            raise PublishError('receipt_mismatch')
        intent['state']='published';atomic(directory/TERMINAL,intent)
        result={**result,'state':'final-published'}
        write_status(directory,{'spec':'hosted-delivery-status/1',**result})
        return result
    finally:mirror_hosted(directory,source)


class Schedule:
    def __init__(self,now):self.first=None;self.last=None;self.next=now
    def changed(self,now):
        if self.first is None:self.first=now
        self.last=now
    def due(self,now):
        if self.first is not None:return now>=min(self.last+DEBOUNCE,self.first+MAX_DEFERRAL)
        return now>=self.next
    def completed(self,now):self.first=self.last=None;self.next=now+CONFIRM_SECONDS


def retry_delay(attempt,random_value=random.random):
    return max(2,min(60,2**min(attempt+1,6)*(0.75+0.5*random_value())))


def selected_files(directory):
    """Only canonical files and referenced native review artifacts, including absent optional inputs. In a folder a
    watcher here watches, the state and the journal are read only when either changed since its Kept last read them;
    the link and containment checks, which read nothing, run every time."""
    names=['state.json','journal.jsonl','plan.json',render.NEEDS_FILE,PROGRAM_LINK]
    if any((directory/name).is_symlink() or not (directory/name).resolve().is_relative_to(directory)
           for name in [*names,'review-artifacts']):raise PublishError('source_path')
    # The files view's reads, which the local page leaves out when they can't be trusted, as the cut does.
    names+=[render.LANE_CHANGES_FILE]
    kept=KEPT.get(str(directory))
    if kept is None:
        artifacts=review_artifacts(render.review_state.read_state(directory),render.review_state.read_journal(directory))
    else:
        artifacts=kept.derive(('artifacts',str(directory)),[directory/'state.json',directory/'journal.jsonl'],public.MAX_SOURCE_BYTES,
                              lambda data:review_artifacts(validated_state(directory,data[0]),validated_journal(data[1])))
    return names+artifacts


def review_artifacts(state,journal):
    """The review artifacts the record names for its queued and planned stories."""
    subjects={row['subject'] for name in ('queue','planned') for row in state.get(name,[])}
    refs={entry['subject']:entry['data']['digest'] for entry in journal if entry['kind']=='review.recorded' and entry['subject'] in subjects}
    names=[]
    for digest in refs.values():
        if not HEX.fullmatch(digest):raise PublishError('source_invalid')
        names.append('review-artifacts/'+digest+'.json')
    return names


def validated_state(directory,data):
    """`delivery_state.read_state` of the state's bytes `data`, refusing as it does."""
    store=render.review_state
    if data is None:raise store.StateError('state_missing',f"no state at {directory/'state.json'}; run init first")
    try:state=json.loads(data.decode('utf-8'))
    except UnicodeDecodeError:raise store.StateError('state_invalid','state is not UTF-8') from None
    except json.JSONDecodeError as error:raise store.StateError('state_invalid',f'state is not JSON: {error}') from None
    errors=store.state_errors(state)
    if errors:raise store.StateError('state_invalid','; '.join(errors))
    return state


def validated_journal(data):
    """`delivery_state.read_journal` of the journal's bytes `data`: its complete lines, refused as it refuses them."""
    store=render.review_state
    data=data or b''
    try:text=data[:data.rfind(b'\n')+1].decode('utf-8')
    except UnicodeDecodeError:raise store.StateError('journal_invalid','journal is not UTF-8') from None
    entries=[]
    for number,line in enumerate(text.split('\n')[:-1],start=1):
        try:entries.append(json.loads(line))
        except json.JSONDecodeError:raise store.StateError('journal_invalid',f'journal line {number} is not JSON') from None
    errors=store.journal_errors(entries)
    if errors:raise store.StateError('journal_invalid','; '.join(errors))
    return entries


def program_link(directory,config):
    """The program hub this delivery links up to, as `view.program`, or None. Taken only from a link the hub's own
    publisher left beside the record once the hub's cut was accepted, on this same viewer, for this same repository:
    a viewer that took the hub takes the link, so no member cut carries one an older viewer would refuse."""
    try:value=read_json(directory/PROGRAM_LINK,optional=True)
    except PublishError:return None
    required={'spec','origin','repositoryId','name','href','receipt'}
    if (not isinstance(value,dict) or not required<=set(value)<=required|PROGRAM_STEPS
        or value['spec']!='hosted-program-link/1' or value['origin']!=config['origin']
        or value['repositoryId']!=config['repositoryId'] or not isinstance(value['name'],str)
        or not 0<len(value['name'])<=200 or not isinstance(value['href'],str)
        or not re.fullmatch(re.escape(config['origin'].rstrip('/'))+r'/p/[a-f0-9]{64}',value['href'])):return None
    try:receipt(value['receipt'],PROGRAM_RENDERER)
    except PublishError:return None
    page=re.escape(config['origin'].rstrip('/'))+r'/d/[a-f0-9]{64}'
    def member(step,*,listed=False):
        fields={'name','href','current'} if listed else {'name','href'}
        return (isinstance(step,dict) and set(step)==fields and isinstance(step['name'],str) and 0<len(step['name'])<=200
                and (step['href'] is None or isinstance(step['href'],str) and re.fullmatch(page,step['href']) is not None)
                and (not listed or type(step['current']) is bool))
    if any(name in value and value[name] is not None and not member(value[name]) for name in ('previous','next')):return None
    if 'members' in value and not (isinstance(value['members'],list) and len(value['members'])<=200
                                   and all(member(step,listed=True) for step in value['members'])):return None
    # Its neighbours and members, for the page's crumb and Go to, when the hub's publisher wrote them.
    return {'name':value['name'],'href':value['href'],**{name:value[name] for name in sorted(PROGRAM_STEPS) if name in value}}


def load_inputs(arguments):
    # Discover the checkout without starting git (which must not inherit the
    # uploader's credential before its configured environment name is known).
    here=Path.cwd().resolve()
    root=next((path for path in (here,*here.parents) if (path/'.git').exists()),None)
    if root is None:raise PublishError('source_path')
    approved=Path(arguments.archive_root).resolve() if getattr(arguments,'archive_root',None) else None
    record_root=Path(arguments.record_root).resolve() if getattr(arguments,'record_root',None) else None
    allowed=lambda path:any(parent is not None and path.is_relative_to(parent) for parent in (root,approved,record_root))
    def source(given):
        if not given:raise PublishError('configuration_or_source_invalid')
        path=root/given
        if not allowed(path.resolve()):raise PublishError('source_path')
        data=regular(path,1024*1024)
        if data is None:raise PublishError('configuration_or_source_invalid')
        return json.loads(data)
    config=views.validate_config(source(arguments.config));binding=source(arguments.binding)
    directory=(binding.get('state') or {}).get('directory')
    if not isinstance(directory,str):raise PublishError('source_path')
    state=(root/(arguments.state_dir or directory)).resolve()
    if not allowed(state):raise PublishError('source_path')
    return views.Inputs(root,config,binding,state)


def collect(inputs,arguments=None):
    directory,root,config=inputs.state_directory,inputs.root,inputs.config
    approved=Path(arguments.archive_root).resolve() if arguments is not None and getattr(arguments,'archive_root',None) else None
    record_root=Path(arguments.record_root).resolve() if arguments is not None and getattr(arguments,'record_root',None) else None
    if not any(parent is not None and directory.is_relative_to(parent) for parent in (root,approved,record_root)):raise PublishError('source_path')
    capture_root=Path(os.path.commonpath((root,directory)))
    deadline=time.monotonic()+CAPTURE_SECONDS-5
    trace={}
    argv=views.runs_argv(config,root)
    def facts(args,answer):
        # Only runs view computes these two display clocks on each read. Keep field
        # presence, unknown starts, freshness and all other inputs in the fingerprint.
        if args[:2]!=('runs','view') or not isinstance(answer,dict) or answer.get('spec')!='run-view/1':
            return answer
        view=copy.deepcopy(answer)
        if (isinstance(view.get('asOf'),str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z',view['asOf'])
                and render._milliseconds(view['asOf']) is not None):
            view['asOf']='1970-01-01T00:00:00Z'
        def rows(parent,key):
            values=parent.get(key)
            return (row for row in values if isinstance(row,dict)) if isinstance(values,list) else ()
        for section in rows(view,'sections'):
            if section.get('id')!='work':continue
            for item in rows(section,'items'):
                for field in rows(item,'fields'):
                    if (field.get('label')=='Elapsed since start' and isinstance(field.get('value'),str)
                            and re.fullmatch(r'[0-9]+s',field['value'])):
                        field['value']='0s'
        return view
    def run(*args):
        remaining=deadline-time.monotonic()
        if remaining<=0:raise PublishError('capture_deadline',transient=True)
        scrub=set(config['scrubEnv'])|({config['hosted']['tokenEnv']} if config['hosted'] else set())
        answer=views.run_json([*argv,*args],timeout=min(config['runs']['timeoutSeconds'],remaining),
                              scrub=list(scrub),cwd=root,new_session=False)
        trace[args]=facts(args,answer)
        return answer
    def cut():
        nonlocal config,argv
        if arguments is not None:
            fresh=load_inputs(arguments)
            if fresh.state_directory!=directory:raise PublishError('source_changed',transient=True)
            config=fresh.config;argv=views.runs_argv(config,root)
        doc=render.review_state.show(directory)
        runs=read_runs(doc,config,argv,run)
        # The same cut the local live view renders: its files view, read here as there.
        # The lanes' runs and the machine's ledger are read here once, each file whole by its rename, and aren't in the
        # inventory: one that moves while the cut is made never makes the cut start again.
        value=public.project(doc,runs,config,source_fingerprint='0'*64,program=program_link(directory,config['hosted']) if config['hosted'] else None,
              plan=render.read_plan_block(directory,doc),needs=render.read_needs_block(directory),
              files=render.read_lane_changes_block(directory),repository=root,
              lane_runs=render.read_lane_runs_block(directory,doc),machine=render.read_machine_block(directory))
        # Close the complete collection interval, including optional inputs and
        # payload construction, rather than verifying APIs before those reads.
        before=copy.deepcopy(trace)
        for args,answer in before.items():
            run(*args)
            if public.encode(trace[args])!=public.encode(answer):raise PublishError('source_changed',transient=True)
        return value
    def inventory():
        names=[str((directory/name).relative_to(capture_root)) for name in selected_files(directory)]
        if arguments is not None:
            for given in (arguments.config,arguments.binding):
                path=root/given
                resolved=path.resolve()
                if path.is_symlink() or not any(parent is not None and resolved.is_relative_to(parent) for parent in (root,approved,record_root)):
                    raise PublishError('source_path')
                names.append(str(resolved.relative_to(capture_root)))
        return names
    value=public.capture(capture_root,inventory,cut)
    base=[value['sourceFingerprint'],[[list(args),answer] for args,answer in trace.items()]]
    value['sourceFingerprint']=fingerprint(base,value)
    BASES.clear();BASES[value['sourceFingerprint']]=base
    return value


# The last cut's fingerprint of what it read but the lanes' runs and the machine, by its own fingerprint: what a cut
# remade over the same record with other runs and machine (`remade`) needs to be fingerprinted as a collection is.
BASES={}


def fingerprint(base,value):
    """A cut's fingerprint: its inventory's and runs' (`base`), then its lanes' runs and machine. A cut with a run going
    is another cut each time the run gets further, and one with the machine each time what it says of the machine
    changes; one with neither keeps its fingerprint."""
    return hashlib.sha256(public.encode([*base,*(value[name] for name in ('laneRuns','machine') if name in value)])).hexdigest()


def remade(value,base,moving):
    """The cut `value`, collected with fingerprint base `base`, with the lanes' runs and machine of `moving`
    (`moving_reads`) in place of its own: what a collection of the same record would give, without reading it."""
    value={name:part for name,part in value.items() if name not in ('laneRuns','machine','sourceFingerprint')}
    for name in ('laneRuns','machine'):
        if moving[name] is not None:value[name]=public.bounded(copy.deepcopy(moving[name]))
    value['sourceFingerprint']=fingerprint(base,value)
    return value


def read_runs(doc,config,argv,run):
    """The summaries of the runs the record names, each read through `run(*args)`, the configured `runs` command."""
    runs={}
    named=render.named_runs(doc)
    if named and argv:
        listing=run('runs','list','--json')
        if not isinstance(listing,dict) or not isinstance(listing.get('runs'),list):raise PublishError('source_invalid',transient=True)
        rows={row['runId']:row for row in listing['runs'] if isinstance(row,dict) and isinstance(row.get('runId'),str)}
        for run_id in named:
            if run_id not in rows:runs[run_id]={'runId':run_id,'unavailable':True}
            else:
                summary=render._read_run(run,run_id,rows[run_id],config['findings']['reportSpecs'])
                if summary is None:raise PublishError('source_invalid',transient=True)
                runs[run_id]=summary
    return runs


def moving_reads(directory,inputs,document):
    """What a cut reads that moves without a record write, as the cut would carry it: the lanes' run files, the
    machine's ledger and the runs view the record names, and what the record's view works out against the clock, its
    status line and queue estimates. `document` is the record as `record_document` reads it."""
    config=inputs.config;argv=views.runs_argv(config,inputs.root);trace=[]
    scrub=list(set(config['scrubEnv'])|{config['hosted']['tokenEnv']})
    def run(*args):
        # Stopped with the watcher, as a collection's child is.
        if CANCELLED.is_set():raise PublishError('source_missing')
        answer=views.run_json([*argv,*args],timeout=config['runs']['timeoutSeconds'],scrub=scrub,cwd=inputs.root,
                              process_registry=CHILDREN,cancelled=CANCELLED)
        trace.append([list(args),answer]);return answer
    read_runs(document,config,argv,run)
    state=document['state'] if isinstance(document.get('state'),dict) else {}
    stories={item['subject'] for name in ('queue','planned') for item in state.get(name) or []
             if isinstance(item,dict) and isinstance(item.get('subject'),str)}
    # As the projection reads it: a closed delivery's cut carries no machine.
    last=[entry['kind'] for entry in document.get('journal') or []
          if isinstance(entry,dict) and entry.get('kind') in ('delivery.closed',*render.REOPENING)][-1:]
    # The record held names this delivery's own claims: the machine's reading opens no state of its own.
    machine=None if last==['delivery.closed'] else public._public_machine(
        render.read_machine_block(directory,owners=[render.claimants_of(directory,document['state'])]),stories)
    # An override that expires, or a check that runs past its median, moves these with the clock alone.
    clock=[render.review_state.delivery_status(document['state'],document['journal']),render.review_state.queue_estimates(document['state'])]
    return {'runs':trace,'clock':clock,'laneRuns':public._public_lane_runs(render.read_lane_runs_block(directory,document)),'machine':machine}


def input_keys(paths,inputs):
    """What a cut of the record reads that only a write changes: each inventory file's key, as `Kept` takes it, and the
    configuration and binding it reads."""
    keys=[]
    for path in paths:
        try:seen=os.lstat(path);keys.append([str(path),seen.st_ino,seen.st_mtime_ns,seen.st_size])
        except FileNotFoundError:keys.append([str(path),None])
    return [keys,json.dumps(inputs.config,sort_keys=True),json.dumps(inputs.binding,sort_keys=True)]


def child_collect(arguments,inputs,source=None):
    if CANCELLED.is_set():raise PublishError('source_missing')
    argv=[sys.executable,'-B',str(Path(__file__).resolve()),'collect','--config',arguments.config,
          '--binding',arguments.binding,'--state-dir',str(source or inputs.state_directory),'--key',arguments.key,'--with-base']
    if getattr(arguments,'archive_root',None):argv.extend(['--archive-root',arguments.archive_root])
    if getattr(arguments,'record_root',None):argv.extend(['--record-root',arguments.record_root])
    scrub=set(inputs.config['scrubEnv'])|{inputs.config['hosted']['tokenEnv']}
    try:answer=views.run_json(argv,timeout=CAPTURE_SECONDS,scrub=list(scrub),cwd=inputs.root,limit=public.MAX_BYTES,process_registry=CHILDREN,cancelled=CANCELLED)
    except views.RunUnavailable:raise PublishError('source_unavailable',transient=True) from None
    # The child answers a refused cut with the projection's code alone.
    if isinstance(answer,dict) and set(answer)=={'refused'}:
        raise refused(public.ProjectionError(answer['refused']) if isinstance(answer['refused'],str) else None)
    if not isinstance(answer,dict) or set(answer)!={'cut','base'} or not isinstance(answer['cut'],dict):return answer
    BASES.clear()
    if isinstance(answer['cut'].get('sourceFingerprint'),str):BASES[answer['cut']['sourceFingerprint']]=answer['base']
    return answer['cut']


def child_transport(arguments,inputs):
    """Bound DNS, connect, upload and response parsing by one process deadline."""
    def request(method,operation,body=None,headers=None):
        if CANCELLED.is_set():raise PublishError('source_missing')
        command=[sys.executable,'-B',str(Path(__file__).resolve()),'request','--config',arguments.config,
                 '--binding',arguments.binding,'--state-dir',str(inputs.state_directory),'--key',arguments.key]
        if getattr(arguments,'archive_root',None):command.extend(['--archive-root',arguments.archive_root])
        if getattr(arguments,'record_root',None):command.extend(['--record-root',arguments.record_root])
        environment={k:v for drop in [{*inputs.config['scrubEnv'],*forge_credentials(arguments,inputs)}] for k,v in os.environ.items() if k not in drop or k==inputs.config['hosted']['tokenEnv']}
        envelope={'method':method,'operation':operation,'body':base64.b64encode(body).decode() if body is not None else None,'headers':headers}
        process=subprocess.Popen(command,cwd=inputs.root,env=environment,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL,start_new_session=True)
        CHILDREN.add(process)
        try:
            if CANCELLED.is_set():raise PublishError('source_missing')
            try:output,_=process.communicate(public.encode(envelope),timeout=UPLOAD_SECONDS)
            except subprocess.TimeoutExpired:
                views._stop(process);process.communicate(timeout=2)
                raise PublishError('transport_timeout',transient=True) from None
            if process.returncode or len(output)>MAX_RESPONSE:raise PublishError('transport',transient=True)
            try:answer=json.loads(output)
            except (ValueError,UnicodeError):raise PublishError('response_invalid') from None
            if set(answer)=={'ok'}:return answer['ok']
            if (set(answer)!={'error','transient'} or answer['error'] not in SAFE_ERRORS
                or type(answer['transient']) is not bool):raise PublishError('response_invalid')
            raise PublishError(answer['error'],transient=answer['transient'])
        finally:
            views._stop(process)
            with contextlib.suppress(subprocess.TimeoutExpired):process.wait(2)
            for stream in (process.stdin,process.stdout):
                if stream is not None:
                    with contextlib.suppress(OSError):stream.close()
            CHILDREN.discard(process)
    return request


def process_started(pid):
    try:
        done=subprocess.run(['ps','-o','lstart=','-p',str(pid)],capture_output=True,text=True,timeout=2,
                            env=PS_ENV)
        return done.stdout.strip() or None
    except (OSError,subprocess.TimeoutExpired):return None


def pid_gone(pid):
    """Whether no process has `pid`, asked of the kernel: a `ps` that didn't answer in time says nothing."""
    try:os.kill(pid,0)
    except ProcessLookupError:return True
    except OSError:pass
    return False


def owner_shape(record):
    fields={'pid','started','scriptDigest','generation'}
    return (isinstance(record,dict) and fields<=set(record)<=fields|{'archiveRoot'}
            and type(record['pid']) is int and record['pid']>1
            and isinstance(record['started'],str) and 0<len(record['started'])<=120
            and all(isinstance(record[k],str) and HEX.fullmatch(record[k]) for k in ('scriptDigest','generation'))
            and ('archiveRoot' not in record or isinstance(record['archiveRoot'],str) and HEX.fullmatch(record['archiveRoot'])))


def process_matches(record):
    if not owner_shape(record):return False
    pid=record['pid']
    if type(pid) is not int or pid<=1 or not isinstance(record['started'],str):return False
    try:
        if os.getpgid(pid)!=pid or process_started(pid)!=record['started']:return False
        done=subprocess.run(['ps','-o','args=','-p',str(pid)],capture_output=True,text=True,timeout=2,env=PS_ENV)
        command=shlex.split(done.stdout)
        if len(command)<4 or command[1]!='-B' or Path(command[2]).name!='hosted.py' or command[3]!='watch':return False
        path=Path(command[2])
        return (path.is_file() and path.stat().st_size<1024*1024
                and hashlib.sha256(path.read_bytes()).hexdigest()==record['scriptDigest']
                and isinstance(record['generation'],str) and HEX.fullmatch(record['generation']) is not None)
    except (OSError,subprocess.TimeoutExpired):return False


def starting(directory):
    """The record of a watcher a start launched whose process still runs, or None: until it takes the lock, the owner
    record doesn't name it."""
    record=read_json(directory/STARTING,optional=True)
    if not owner_shape(record):return None
    for _ in range(3):  # a machine too busy to answer `ps` in time is asked again while the process is there
        if process_matches(record):return record
        if pid_gone(record['pid']):return None
    return None


def on_its_way(directory):
    """Whether a launched watcher still runs without the lock: another start waits for it, where a retry would end it."""
    return not locked(directory/LOCK) and starting(directory) is not None


def stop(directory):
    record=read_json(directory/OWNER,optional=True)
    if not locked(directory/LOCK) or not process_matches(record):
        launched=starting(directory)
        if launched is not None:record=launched
        elif not locked(directory/LOCK):return False
        else:raise PublishError('owner_identity_mismatch')
    os.kill(record['pid'],signal.SIGTERM)
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if not locked(directory/LOCK) and process_started(record['pid']) is None:return True
        time.sleep(.05)
    raise PublishError('owner_stop_timeout')


# Sibling deliveries: read another repository's published cut the way the trusted viewer does, with no credential.

SIBLING_SNAPSHOT = 'sibling-snapshot/1'
SIBLING_SECONDS = 10
SIBLING_CURRENT_BYTES = 4096
SIBLING_LINK = re.compile(r'^(https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?|http://127\.0\.0\.1:[0-9]{1,5})'
                          r'/d/([a-f0-9]{64})$')
SIBLING_STALE_AFTER_MS = 120000
# The viewer's terminal test: the last of these in a cut's journal is delivery.closed.
TERMINAL_KINDS = ('delivery.closed', 'lane.assigned', 'candidate.handed', 'check.started')


class SiblingRead(Exception):
    """Why a sibling read failed: unavailable or incompatible, as the trusted viewer says it."""
    def __init__(self, outcome):
        super().__init__(outcome)
        self.outcome = outcome


def sibling_get(origin, path, limit, deadline):
    """GET ``origin + path`` with no credential and no redirect, bounded in bytes and time; the bytes, or SiblingRead.

    The request carries only Accept: no Authorization, no Cookie, whatever the
    environment holds. A redirect, an HTTP error, a timeout or any network
    failure is unavailable; a wrong content type or an oversized answer is
    incompatible, as the viewer reads them.
    """
    parts = urlsplit(origin)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SiblingRead('unavailable')
    connection = (http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=remaining,
                                              context=ssl.create_default_context()) if parts.scheme == 'https'
                  else http.client.HTTPConnection(parts.hostname, parts.port, timeout=remaining))
    try:
        connection.putrequest('GET', path, skip_accept_encoding=True)
        connection.putheader('Accept', 'application/json')
        connection.endheaders()
        response = connection.getresponse()
        if response.status != 200:
            raise SiblingRead('unavailable')
        if response.getheader('Content-Type', '').split(';')[0].strip() != 'application/json':
            raise SiblingRead('incompatible')
        data = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SiblingRead('unavailable')
            if connection.sock:
                connection.sock.settimeout(remaining)
            chunk = response.read1(min(65536, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > limit:
                raise SiblingRead('incompatible')
        return bytes(data)
    except (OSError, http.client.HTTPException, TimeoutError):
        raise SiblingRead('unavailable') from None
    finally:
        connection.close()


def sibling_current(origin, public_id, deadline):
    """The sibling's current receipt, checked as the viewer checks it."""
    try:
        row = json.loads(sibling_get(origin, f'/d/{public_id}/current', SIBLING_CURRENT_BYTES, deadline))
    except (ValueError, UnicodeError, RecursionError):
        raise SiblingRead('incompatible') from None
    count = lambda key: integer(row.get(key)) if isinstance(row, dict) else False
    if (not isinstance(row, dict) or row.get('protocolVersion') != PROTOCOL or row.get('rendererVersion') != RENDERER
            or not all(count(key) for key in ('epoch', 'sequence', 'publishedAt', 'sourceConfirmedAt', 'serverNow'))
            or row['epoch'] < 1 or row['sequence'] < 1
            or not all(isinstance(row.get(key), str) and HEX.fullmatch(row[key]) for key in ('digest', 'sourceFingerprint'))
            or row.get('staleAfterMs') != SIBLING_STALE_AFTER_MS or not isinstance(row.get('stale'), bool)
            or row['sourceConfirmedAt'] > row['serverNow']):
        raise SiblingRead('incompatible')
    return row


def terminal_cut(value):
    """Whether a cut is a confirmed close: delivery.closed is the last of the viewer's terminal kinds in its journal."""
    last = None
    for entry in value['document'].get('journal', []):
        if isinstance(entry, dict) and entry.get('kind') in TERMINAL_KINDS:
            last = entry['kind']
    return last == 'delivery.closed'


def sibling_stories(state):
    """The sibling's stories from its cut's planned and queue: a queued story's stage over a planned one's."""
    stories = {}
    for name in ('planned', 'queue'):
        for row in state.get(name, []):
            story = {'subject': row['subject'], 'title': row.get('title', ''), 'stage': row['stage']}
            if row.get('changeRequest'):
                story['changeRequest'] = row['changeRequest']
            stories[row['subject']] = story
    return list(stories.values())


def read_sibling(name, link, parent, *, timeout=SIBLING_SECONDS):
    """One sibling-snapshot/1 entry: read ``link``'s current cut, then its body by digest, as the viewer does.

    The body's bytes must hash to the digest current names, validate as the
    hosted snapshot this generation publishes, and carry current's fingerprint;
    anything else is incompatible. A cut whose tracker parent isn't ``parent``
    is other-epic and carries no stories. A cut the service calls stale is
    stale, unless it is a confirmed terminal cut and current, read again, names
    nothing newer: the viewer retains such a cut rather than labelling it stale.
    """
    entry = {'name': name, 'link': link, 'readAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    matched = SIBLING_LINK.fullmatch(link) if isinstance(link, str) else None
    if not matched:
        return {**entry, 'outcome': 'unavailable'}
    origin, public_id = matched.group(1), matched.group(2)
    deadline = time.monotonic() + timeout
    try:
        meta = sibling_current(origin, public_id, deadline)
        data = sibling_get(origin, f"/d/{public_id}/snapshots/{meta['digest']}", public.MAX_BYTES, deadline)
        if hashlib.sha256(data).hexdigest() != meta['digest']:
            raise SiblingRead('incompatible')
        try:
            value = json.loads(data)
            public.validate(value)
            stories = sibling_stories(value['document']['state'])
        except (ValueError, UnicodeError, RecursionError, KeyError, TypeError, public.ProjectionError):
            # A body the schema admits but whose rows the reader can't use is incompatible for this sibling alone.
            raise SiblingRead('incompatible') from None
        if value['sourceFingerprint'] != meta['sourceFingerprint']:
            raise SiblingRead('incompatible')
        state = value['document']['state']
        stale = meta['stale'] or meta['serverNow'] - meta['sourceConfirmedAt'] >= SIBLING_STALE_AFTER_MS
        terminal = terminal_cut(value)
        if terminal and stale:
            try:
                again = sibling_current(origin, public_id, deadline)
                newer = (again['epoch'], again['sequence']) > (meta['epoch'], meta['sequence'])
            except SiblingRead:
                newer = True  # a cut that can't be confirmed current isn't retained
            terminal = not newer
    except SiblingRead as failed:
        return {**entry, 'outcome': failed.outcome}
    meta_row = state.get('meta', {})
    kept = {key: meta_row[key] for key in ('trackerParent', 'updatedAt', 'closing') if key in meta_row}
    if meta_row.get('trackerParent') != parent:
        return {**entry, 'outcome': 'other-epic', **kept}
    outcome = 'stale' if stale and not terminal else 'read'
    return {**entry, 'outcome': outcome, **kept, 'stale': stale, 'terminal': terminal,
            'stories': stories}


def read_siblings(directory, *, timeout=SIBLING_SECONDS):
    """A sibling-snapshot/1 read of every sibling the record in ``directory`` names, each with its own deadline."""
    record = read_json(Path(directory) / 'state.json', optional=True) or {}
    parent = (record.get('meta') or {}).get('trackerParent')
    rows = [row for row in record.get('siblings') or [] if isinstance(row, dict)]
    return {'schemaVersion': SIBLING_SNAPSHOT, 'takenAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'siblings': [read_sibling(row.get('name'), row.get('link'), parent, timeout=timeout) for row in rows]}


def generation(arguments):
    return Path(arguments.generation or Path(__file__).resolve().parents[3]).absolute()


# The states away from current: each carries `since`, when the stretch away began, kept across writes of the stretch.
AWAY=('retrying','failed','stopped','final-publication-pending')


def write_status(directory,value):
    """Write the publisher's status, with `since` for a state away from current. An attempt's `pending` within a
    stretch keeps the stretch's `since`; only current, or a final published, ends it."""
    if value['state'] in (*AWAY,'pending'):
        try:prior=read_json(directory/STATUS,optional=True)
        except PublishError:prior=None
        kept=prior.get('since') if isinstance(prior,dict) and prior.get('state') in (*AWAY,'pending') else None
        if integer(kept):value={**value,'since':kept}
        elif value['state'] in AWAY:value={**value,'since':int(time.time()*1000)}
    atomic(directory/STATUS,value)


def status(directory,config,key):
    return steady(directory,lambda:status_once(directory,config,key))


def status_once(directory,config,key):
    value=read_json(directory/STATUS,optional=True)
    if value is None:value={'spec':'hosted-delivery-status/1','state':'disabled'}
    if (not isinstance(value,dict) or not set(value)<={'spec','state','code','sourceConfirmedAt','receipt','since'}
        or value.get('spec')!='hosted-delivery-status/1' or value.get('state') not in ('pending','current','retrying','failed','stopped','disabled','final-published','final-publication-pending')
        or 'code' in value and (not isinstance(value['code'],str) or value['code'] not in SAFE_ERRORS)
        or 'sourceConfirmedAt' in value and not integer(value['sourceConfirmedAt'])
        or 'since' in value and not integer(value['since'])):raise PublishError('status_corrupt')
    if value['state'] in ('current','final-published') and not {'receipt','sourceConfirmedAt'}<=set(value):raise PublishError('status_corrupt')
    if value['state'] in ('failed','retrying') and 'code' not in value:raise PublishError('status_corrupt')
    if 'receipt' in value:receipt(value['receipt'],PROGRAM_RENDERER if kind_of(key)=='program' else RENDERER)
    identity=read_json(directory/IDENTITY,optional=True)
    if identity is not None:
        Publisher(directory,config,key).check_identity()
        page='/p/' if kind_of(key)=='program' else '/d/'
        value={**value,'url':config['origin']+page+identity['publicId']}
    return value


@contextlib.contextmanager
def monitor_liveness(alive,stop):
    """Observe source loss even while the main thread waits on a recorded child."""
    done=threading.Event()
    CANCELLED.clear()
    def observe():
        while not done.wait(.1):
            if not alive():
                stop(None,None)
                return
    thread=threading.Thread(target=observe,daemon=True)
    thread.start()
    try:yield
    finally:
        done.set();thread.join(1);CANCELLED.clear()


def program_members(directory):
    """The files a hub's cut is drawn from: its program.json, and each record, archive and hosted line's state.json,
    journal and Needs you list. Read only for the folders it names, so a change to any of them is seen without collecting."""
    names=[directory/PROGRAM_DOCUMENT]
    try:doc=json.loads(regular(directory/PROGRAM_DOCUMENT,16*1024*1024) or b'null')
    except ValueError:doc=None
    for line in (doc or {}).get('lines') or [] if isinstance(doc,dict) else []:
        found=line.get('found') if isinstance(line,dict) else None
        if isinstance(found,dict) and found.get('source') in ('record','archive','hosted') and isinstance(found.get('path'),str):
            names.extend(Path(found['path'])/name for name in ('state.json','journal.jsonl',render.NEEDS_FILE))
    return names


def forge_credentials(arguments,inputs):
    """The names a hub's watcher keeps for its program's forge snapshot: those the binding's `state.forgeSnapshot` argv
    passes with `--token-env` and `--user-env`. A member's watcher that publishes its hub keeps them too, so the hub's
    watcher its kick starts has them; any other watcher keeps none. No collect a member's watcher runs holds them."""
    if not getattr(arguments,'program_plan',None) and not getattr(arguments,'hub_command',None):return set()
    spec=((inputs.binding or {}).get('state') or {}).get('forgeSnapshot') if isinstance(inputs.binding,dict) else None
    argv=spec.get('argv') if isinstance(spec,dict) else None
    if not isinstance(argv,list):return set()
    names=set()
    for index,part in enumerate(argv):
        if not isinstance(part,str):continue
        for flag in ('--token-env','--user-env'):
            if part==flag and index+1<len(argv) and isinstance(argv[index+1],str):names.add(argv[index+1])
            elif part.startswith(flag+'='):names.add(part[len(flag)+1:])
    return names


def watcher_environment(arguments,inputs):
    """A watcher's environment: without the configured scrubbed names, but with the publishing credential, and, for a
    hub, the forge credentials its program's snapshot reads."""
    kept={inputs.config['hosted']['tokenEnv']}|forge_credentials(arguments,inputs)
    return {k:v for k,v in os.environ.items() if k not in inputs.config['scrubEnv'] or k in kept}


def program_collect(arguments,inputs):
    """A hub's cut, from this release's run-delivery `program-cut` on its program plan: the program as its members
    are now. Run without the publishing credential, as every collect is, but with the forge credentials the program's
    forge snapshot reads, so forge merges reach the hub."""
    if CANCELLED.is_set():raise PublishError('source_missing')
    script=generation(arguments)/'skills/run-delivery/scripts/run_delivery.py'
    argv=[sys.executable,'-B',str(script),'program-cut','--plan',arguments.program_plan]
    scrub=(set(inputs.config['scrubEnv'])-forge_credentials(arguments,inputs))|{inputs.config['hosted']['tokenEnv']}
    # A pass may fetch (up to 120 s) and take the forge snapshot (its own timeout) before it projects.
    # Its warnings go to the watcher's stderr, the hub's log.
    try:answer=views.run_json(argv,timeout=PROGRAM_CAPTURE_SECONDS,scrub=list(scrub),cwd=inputs.root,limit=public.MAX_BYTES,process_registry=CHILDREN,cancelled=CANCELLED,stderr=None)
    except views.RunUnavailable:raise PublishError('source_unavailable',transient=True) from None
    return answer


def program_links(arguments,inputs):
    """After the viewer accepts a hub cut, this release's run-delivery `program-links` leaves the hub's link beside each
    member record this publisher holds and republishes each such archived member once. It resumes archived members'
    publishers, so it keeps the publishing credential. What it says goes to the hub's log; it never stops the hub."""
    script=generation(arguments)/'skills/run-delivery/scripts/run_delivery.py'
    argv=[sys.executable,'-B',str(script),'program-links','--plan',arguments.program_plan]
    scrub=set(inputs.config['scrubEnv'])-{inputs.config['hosted']['tokenEnv']}
    try:answer=views.run_json(argv,timeout=PROGRAM_CAPTURE_SECONDS,scrub=list(scrub),cwd=inputs.root,process_registry=CHILDREN,cancelled=CANCELLED)
    except views.RunUnavailable as error:answer={'said':[f'hosted hub: members not linked: {error}']}
    said=answer.get('said') if isinstance(answer,dict) else None
    for line in said if isinstance(said,list) else []:print(line,file=sys.stderr,flush=True)


def kick_hub(arguments,inputs,last):
    """A member's watcher pass publishes its program's hub, as the workflow commands do: when the hub's own watcher
    isn't running and the hub hasn't published its Complete cut, start the hub's publish in the background, at most
    once a minute. A running hub watcher sees the member's record move by itself, so nothing is started then.
    Returns when it last started one."""
    folder=getattr(arguments,'hub_folder',None);root=getattr(arguments,'hub_root',None)
    try:command=json.loads(getattr(arguments,'hub_command',None) or 'null')
    except ValueError:command=None
    if not folder or not root or not isinstance(command,list) or not all(isinstance(part,str) for part in command):return last
    now=time.monotonic()
    if last is not None and now-last<HUB_KICK_SECONDS:return last
    hub=Path(folder)
    try:
        finished=read_json(hub/STATUS,optional=True)
        if isinstance(finished,dict) and finished.get('state')=='final-published':return last
        owner=read_json(hub/OWNER,optional=True)
        if owner is not None and locked(hub/LOCK) and process_matches(owner):return last
        if hub.is_dir() and on_its_way(hub):return last
    except (PublishError,OSError):pass
    environment=watcher_environment(arguments,inputs)
    try:
        hub.mkdir(parents=True,exist_ok=True)
        with open(hub/HUB_LOG,'ab') as sink:
            subprocess.Popen(command,cwd=root,env=environment,stdin=subprocess.DEVNULL,stdout=sink,stderr=subprocess.STDOUT,
                             start_new_session=True)
    except OSError:pass
    return now


def log_attempt(directory,code,transient,name=None):
    """Say why an attempt failed beside the record, as a hub's passes do in its own log: a refusal about a
    configuration variable names it, never its value."""
    line={'at':int(time.time()*1000),'code':code,'transient':transient,**({'name':name} if name else {})}
    with open(directory/WATCH_LOG,'a',encoding='utf-8') as log:log.write(json.dumps(line)+'\n')


def last_failure(directory,since):
    """The code of the newest failed attempt a watcher logged beside the record at or after `since`, or None."""
    try:lines=(directory/WATCH_LOG).read_bytes()[-MAX_RESPONSE:].splitlines()
    except OSError:return None
    for line in reversed(lines):
        try:row=json.loads(line)
        except ValueError:continue
        if not isinstance(row,dict) or not integer(row.get('at')) or row.get('code') not in SAFE_ERRORS:continue
        return row['code'] if row['at']>=since else None
    return None


def seat_publishes(directory):
    """Whether this checkout's seat publishes the delivery whose record is `directory`: an unshared record's does, and
    a shared one's while it holds delivery and has taken what was carried. Anything unreadable is no."""
    try:return render.review_state._collab().delivery_taken(directory) is not False
    except Exception:return False


def watch(arguments,inputs):
    directory=inputs.state_directory;config=inputs.config
    owned_directory=directory.stat()
    generation_path=generation(arguments);resolved=generation_path.resolve()
    expected=Path(arguments.generation_target).resolve() if getattr(arguments,'generation_target',None) else resolved
    script_digest=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    prior_retry=read_json(directory/RETRY,optional=True)
    retry_seen=prior_retry.get('nonce') if isinstance(prior_retry,dict) else None
    halted=False;attempt=0;retry_at=0;resume=arguments.resume;terminal_done=False
    approved=Path(arguments.archive_root).resolve() if getattr(arguments,'archive_root',None) else directory
    schedule=Schedule(time.monotonic());previous=None;running=True
    program=getattr(arguments,'program_plan',None) is not None
    # An archive's watcher publishes its final cut and nothing else; a live delivery's archive root is another folder.
    archive=not program and getattr(arguments,'archive_root',None) is not None and directory.resolve()==approved
    kicked=None
    # What each pass reads of the record and its sidecars, read again only where a file changed: the monitor thread's
    # check and the main loop's share it.
    kept=Kept()
    # The last cut collected in full, as its bytes, under what it read: a confirmation over the same inputs sends it again.
    held=None
    def alive():
        try:
            current=directory.stat()
            # A hub lives while its program.json does; a delivery while its record does.
            held=((directory/PROGRAM_DOCUMENT).is_file() if program
                  else (directory/'state.json').is_file() and (directory/'journal.jsonl').is_file())
            return ((current.st_dev,current.st_ino)==(owned_directory.st_dev,owned_directory.st_ino) and held
                    and generation_path.exists() and generation_path.resolve()==resolved==expected and Path(__file__).is_file())
        except OSError:return False
    def requested():
        """The final cut asked for, or None: a reopened live record supersedes its old terminal request."""
        intent=None if program else read_terminal(directory,approved,kept)
        if intent is not None and directory!=approved and kept.finished(directory)!=intent['entry']:
            (directory/TERMINAL).unlink();return None
        return intent
    until=None
    def within_window():
        """Whether the watcher goes on. An archive's has only its final cut to send: it ends once the request's window
        has, or once the request can't be read, for any reason, absent included. A live delivery's goes on while its
        record does, whether or not its request can be read: the last deadline it read stands through a read that
        fails, and each pass reads the request itself, where a refusal is said."""
        nonlocal until
        if not alive():return False
        try:
            intent=None if program else read_terminal(directory,approved,kept)
            until=None if intent is None else intent['retryUntil']
        except (PublishError,OSError,ValueError):
            if archive:return False
        else:
            if archive and intent is None:return False
        return until is None or int(time.time()*1000)<until
    @contextlib.contextmanager
    def reason_left():
        """Nobody reads this process's output, so the fault that ends it is left beside the record."""
        try:yield
        except Exception as error:
            if alive():
                code=error.code if isinstance(error,PublishError) else refused(error).code
                write_status(directory,{'spec':'hosted-delivery-status/1','state':'failed','code':code})
                log_attempt(directory,code,False)
            raise
    def signal_stop(signum,frame):
        nonlocal running
        running=False
        CANCELLED.set()
        for process in list(CHILDREN):
            if process.poll() is None:views._stop(process)
    signal.signal(signal.SIGTERM,signal_stop);signal.signal(signal.SIGINT,signal_stop)
    with lock(directory/LOCK,blocking=False),watching(directory,kept):
        if not alive():raise PublishError('source_missing')
        token=os.environ.get(config['hosted']['tokenEnv'],'')
        try:secret_values=configured_secrets(config);unbounded=None
        except PublishError as error:secret_values=();unbounded=error
        publisher=Publisher(directory,config['hosted'],arguments.key,secret_values=secret_values,alive=lambda:running and alive(),
                            kind='program' if program else 'delivery',may_resume=lambda:seat_publishes(directory))
        status(directory,config['hosted'],arguments.key)
        # What an earlier watcher failed or stopped on isn't this one's: a reader takes the status for the running watcher's.
        if (read_json(directory/STATUS,optional=True) or {}).get('state') in (None,*AWAY):
            write_status(directory,{'spec':'hosted-delivery-status/1','state':'pending'})
        if unbounded is not None:
            # Nothing publishes with a secret the cut could keep in part: the watcher halts on it, naming its variable.
            halted=True;write_status(directory,{'spec':'hosted-delivery-status/1','state':'failed','code':unbounded.code})
            log_attempt(directory,unbounded.code,False,unbounded.name)
        atomic(directory/OWNER,{'pid':os.getpid(),'started':process_started(os.getpid()),'scriptDigest':script_digest,
                               'generation':hashlib.sha256(str(resolved).encode()).hexdigest(),
                               'archiveRoot':hashlib.sha256(str(approved).encode()).hexdigest()})
        try:
            Transport(config['hosted']['origin'],config['hosted']['repositoryId'],publisher.identity['publicId'],token)
            publisher.api=child_transport(arguments,inputs)
        except PublishError as error:
            halted=True;write_status(directory,{'spec':'hosted-delivery-status/1','state':'failed','code':error.code})
        with reason_left(),monitor_liveness(within_window,signal_stop):
            while running and alive():
                now=time.monotonic()
                try:request=read_json(directory/RETRY,optional=True,kept=kept)
                except PublishError as error:
                    if not error.transient:raise
                    request=None  # read again next pass
                if request is not None:
                    if not isinstance(request,dict) or set(request)!={'nonce','resume'} or not isinstance(request['nonce'],str) or not HEX.fullmatch(request['nonce']) or type(request['resume']) is not bool:raise PublishError('retry_corrupt')
                    if request['nonce']!=retry_seen:
                        retry_seen=request['nonce'];resume=request['resume'];retry_at=0;schedule.next=now
                        try:
                            Transport(config['hosted']['origin'],config['hosted']['repositoryId'],publisher.identity['publicId'],token)
                            publisher.api=child_transport(arguments,inputs);halted=False
                        except PublishError as error:
                            halted=True;write_status(directory,{'spec':'hosted-delivery-status/1','state':'failed','code':error.code})
                if not halted and now<retry_at:
                    with contextlib.suppress(PublishError,OSError,ValueError):requested()
                    time.sleep(.25);continue
                try:
                    fresh=load_inputs(arguments)
                    if fresh.config['hosted']!=config['hosted'] or fresh.state_directory!=directory:
                        raise PublishError('configuration_changed')
                    publisher.secrets=configured_secrets({**fresh.config,'hosted':config['hosted']})
                    intent=requested()
                    if intent is not None:
                        if not halted and now>=retry_at:
                            source=terminal_source(intent,approved)
                            result=terminal_step(publisher,lambda:child_collect(arguments,fresh,source),approved,resume=resume)
                            resume=False
                            if result['state'] in ('final-published','final-publication-pending'):
                                terminal_done=True;break
                            continue
                    inventory=program_members(directory) if program else [directory/name for name in selected_files(directory)]
                    # A lane's run and the machine move without the record. They aren't in this signature: the cut each
                    # confirmation makes, CONFIRM_SECONDS after the last, reads the run's file and the ledger, so a change
                    # in them alone publishes then, and never sooner.
                    signature=[(str(path),path.stat().st_mtime_ns,path.stat().st_size)
                               if path.exists() else (str(path),None) for path in inventory]
                    if signature!=previous:schedule.changed(now);previous=signature
                    if not halted and now>=retry_at and schedule.due(now):
                        drawn=[]
                        def cut():
                            nonlocal held
                            if program:value=program_collect(arguments,fresh)
                            else:
                                # A record no write has changed since the last cut is not collected again: only what
                                # moves without a write is read, and the same reads give the same cut. Anything that
                                # can't be read here is left to the collection, which says why.
                                try:keys,moving=input_keys(inventory,fresh),moving_reads(directory,fresh,kept.record(directory))
                                except (PublishError,views.RunUnavailable,public.ProjectionError,OSError,ValueError,KeyError,TypeError):
                                    keys=moving=None
                                if (keys is not None and held is not None and held['keys']==keys
                                        and [held['moving'][name] for name in ('runs','clock')]==[moving[name] for name in ('runs','clock')]):
                                    # The same record's cut, remade with the lanes' runs and the machine read now: what the
                                    # held cut carries of them may have been read later than `held['moving']`. Remade with
                                    # the fingerprint it holds, it is the held cut, whose value and bytes are sent as held.
                                    value,base=remade(held['value'],held['base'],moving),held['base']
                                    if value['sourceFingerprint']==held['value']['sourceFingerprint']:value=held['value']
                                else:
                                    value=child_collect(arguments,fresh)
                                    base=BASES.get(value.get('sourceFingerprint')) if isinstance(value,dict) else None
                                if keys is None or base is None:held=publisher.encoded=None
                                elif held is None or value is not held['value']:
                                    held={'keys':keys,'moving':moving,'base':base,'value':value,'cut':public.encode(value)}
                                    publisher.encoded=(value,held['cut'])
                                else:held={**held,'keys':keys,'moving':moving}
                            drawn.append(value);return value
                        result=publisher.step(cut,resume=resume)
                        resume=False;attempt=0;schedule.completed(time.monotonic())
                        # The hub links its members up once the viewer holds its cut; a member's pass publishes its hub.
                        if program:program_links(arguments,fresh)
                        else:kicked=kick_hub(arguments,fresh,kicked)
                        # A Complete hub's cut is its last: once the viewer holds it, the hub's watcher stops for good.
                        if program and drawn and drawn[-1]['program']['state']=='Complete':
                            if alive():write_status(directory,{'spec':'hosted-delivery-status/1',**result,'state':'final-published'})
                            terminal_done=True;break
                        if alive():write_status(directory,{'spec':'hosted-delivery-status/1',**result})
                except Exception as error:  # any fault is said and tried again: a watcher that ends here ends unseen
                    code=error.code if isinstance(error,PublishError) else refused(error).code
                    transient=error.transient if isinstance(error,PublishError) else True
                    # What a halted watcher failed on stands until a retry: a read that fails once doesn't make it one that retries.
                    if alive() and not (halted and transient):
                        write_status(directory,{'spec':'hosted-delivery-status/1','state':'retrying' if transient else 'failed','code':code})
                        # A pass of a watcher already halted is no attempt: its refusal was logged when it halted.
                        if not halted:log_attempt(directory,code,transient,getattr(error,'name',None))
                    if transient:retry_at=time.monotonic()+retry_delay(attempt);attempt+=1
                    else:halted=True
                # Fixed short sleeps keep record/generation disappearance independent
                # of a long retry interval and fixture cleanup.
                time.sleep(.25)
        with reason_left():
            if directory.exists() and alive():
                intent=read_terminal(directory,approved)
                if intent and not terminal_done:
                    intent['state']='final-publication-pending';atomic(directory/TERMINAL,intent)
                    write_status(directory,{'spec':'hosted-delivery-status/1','state':'final-publication-pending','code':'final_publication_pending'})
                    mirror_hosted(directory,terminal_source(intent,approved))
                elif not terminal_done:write_status(directory,{'spec':'hosted-delivery-status/1','state':'stopped'})


def start(arguments,inputs):
    directory=inputs.state_directory
    with lock(directory/CONTROL):
        if getattr(arguments,'generation_target',None) and generation(arguments).resolve()!=Path(arguments.generation_target).resolve():
            raise PublishError('source_missing')
        owner=read_json(directory/OWNER,optional=True)
        approved=Path(arguments.archive_root).resolve() if getattr(arguments,'archive_root',None) else directory
        intent=read_terminal(directory,approved)
        if intent and directory!=approved and finished_entry(record_document(directory))!=intent['entry']:
            (directory/TERMINAL).unlink();intent=None
        if intent and intent['state']=='published':return status(directory,inputs.config['hosted'],arguments.key)
        # A hub that published its Complete cut stopped for good: that cut stands, and nothing starts it again.
        finished=read_json(directory/STATUS,optional=True)
        if kind_of(arguments.key)=='program' and isinstance(finished,dict) and finished.get('state')=='final-published':
            return status(directory,inputs.config['hosted'],arguments.key)
        if intent and arguments.resume:
            at=int(time.time()*1000)
            intent.update(requestedAt=at,retryUntil=at+FINAL_RETRY_SECONDS*1000,
                          state='publication-pending' if intent['digest'] else 'capture-pending')
            atomic(directory/TERMINAL,intent)
        current_digest=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        current_generation=hashlib.sha256(str(generation(arguments).resolve()).encode()).hexdigest()
        if locked(directory/LOCK):
            if not process_matches(owner):raise PublishError('owner_identity_mismatch')
            # One watcher per archive: a retry while it runs leaves it, which takes the retry request itself, unless a
            # resume finds it failed or stopped.
            if (getattr(arguments,'operation',None)=='retry' and getattr(arguments,'archive_root',None)
                    and not (arguments.resume and status(directory,inputs.config['hosted'],arguments.key)['state'] in ('failed','stopped'))):
                return status(directory,inputs.config['hosted'],arguments.key)
            approved=Path(arguments.archive_root).resolve() if getattr(arguments,'archive_root',None) else directory
            if (not arguments.resume and getattr(arguments,'operation',None)!='retry'
                and owner['scriptDigest']==current_digest and owner['generation']==current_generation
                and owner.get('archiveRoot')==hashlib.sha256(str(approved).encode()).hexdigest()):
                return status(directory,inputs.config['hosted'],arguments.key)
            stop(directory)
        # A watcher an earlier start launched and didn't stay to see take the lock: this start waits for it, unless it
        # asks for one that resumes, retries or runs other code, when that one ends first and one is ever on its way.
        shape={'scriptDigest':current_digest,'generation':current_generation,'archiveRoot':hashlib.sha256(str(approved).encode()).hexdigest()}
        launched=starting(directory)
        if launched is not None and (arguments.resume or getattr(arguments,'operation',None)=='retry'
                                     or any(launched.get(name)!=value for name,value in shape.items())):
            stop(directory);launched=None
        if launched is not None:
            if came_up(directory,launched['pid'],lambda:pid_gone(launched['pid'])):
                return status(directory,inputs.config['hosted'],arguments.key)
            # It ended without the lock, as one that was finishing does: a fresh one starts.
        # A secret the bounded cut could keep in part is refused here, by name, before any watcher starts; the status
        # says so, for every view that reads it.
        try:configured_secrets(inputs.config)
        except PublishError as error:
            write_status(directory,{'spec':'hosted-delivery-status/1','state':'failed','code':error.code});raise
        command=[sys.executable,'-B',str(Path(__file__).resolve()),'watch','--config',arguments.config,'--binding',arguments.binding,
                 '--state-dir',str(directory),'--key',arguments.key,'--generation',str(generation(arguments))]
        if arguments.resume:command.append('--resume')
        if getattr(arguments,'generation_target',None):command.extend(['--generation-target',arguments.generation_target])
        if getattr(arguments,'archive_root',None):command.extend(['--archive-root',arguments.archive_root])
        if getattr(arguments,'record_root',None):command.extend(['--record-root',arguments.record_root])
        if getattr(arguments,'program_plan',None):command.extend(['--program-plan',arguments.program_plan])
        for name in ('hub_folder','hub_root','hub_command'):
            if getattr(arguments,name,None):command.extend(['--'+name.replace('_','-'),getattr(arguments,name)])
        environment=watcher_environment(arguments,inputs)
        # A hub's watcher says what its passes found (a forge snapshot that failed, members not linked) in the hub's log.
        with (open(directory/HUB_LOG,'ab') if getattr(arguments,'program_plan',None) else contextlib.nullcontext(subprocess.DEVNULL)) as said:
            child=subprocess.Popen(command,cwd=inputs.root,env=environment,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                   stderr=said,start_new_session=True)
        # A machine too busy to answer `ps` in time is asked again: unrecorded, the child couldn't be stopped or waited for.
        asked=time.monotonic()+OWNER_START_SECONDS
        while (began:=process_started(child.pid)) is None and child.poll() is None and time.monotonic()<asked:time.sleep(.05)
        record={**shape,'pid':child.pid,'started':began}
        if owner_shape(record):atomic(directory/STARTING,record)
        try:up=came_up(directory,child.pid,lambda:child.poll() is not None)
        except PublishError:
            # Only this freshly started child is eligible for cleanup.
            child.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):child.wait(2)
            raise
        if not up:raise PublishError('owner_start_failed')
        return status(directory,inputs.config['hosted'],arguments.key)


def came_up(directory,pid,ended):
    """Whether the watcher `pid` took the lock, waited for; False once it has `ended` without it."""
    deadline=time.monotonic()+OWNER_START_SECONDS
    while time.monotonic()<deadline:
        if ended():return False
        owner=read_json(directory/OWNER,optional=True)
        if owner and owner.get('pid')==pid and locked(directory/LOCK):return True
        time.sleep(.05)
    raise PublishError('owner_start_timeout')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['start','status','retry','stop','watch','collect','request','siblings'])
    views.add_input_arguments(parser)
    parser.add_argument('--key')
    parser.add_argument('--generation')
    parser.add_argument('--generation-target')
    parser.add_argument('--archive-root')
    parser.add_argument('--record-root')
    parser.add_argument('--with-base',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--program-plan',help="a program hub's plan: the watcher publishes its program cut")
    parser.add_argument('--hub-folder',help="a member's program hub folder: each pass publishes the hub when its watcher is down")
    parser.add_argument('--hub-root',help='where the hub publishes from')
    parser.add_argument('--hub-command',help='the command that publishes the hub, as a JSON list')
    arguments=parser.parse_args(argv)
    if arguments.operation=='siblings':
        # Reads only other deliveries' public cuts: no configuration, key or credential of this repository's.
        if not arguments.state_dir:parser.error('siblings needs --state-dir')
        directory=Path(arguments.state_dir).absolute()
        if not directory.is_dir():print(json.dumps({'error':'source_path'}));return 1
        try:answer=read_siblings(directory)
        except (PublishError,OSError,ValueError,TypeError,AttributeError):print(json.dumps({'error':'source_invalid'}));return 1
        print(json.dumps(answer,ensure_ascii=False,sort_keys=True));return 0
    if not arguments.key:parser.error('the following arguments are required: --key')
    try:
        inputs=load_inputs(arguments)
        directory=inputs.state_directory
        if not directory.is_dir():raise PublishError('source_path')
        if inputs.config['hosted'] is None:raise PublishError('not_configured')
        if arguments.operation=='collect':
            try:
                answer=collect(inputs,arguments)
                # A watcher's child gives its watcher the cut's fingerprint base too, to remake it later.
                if arguments.with_base:answer={'cut':answer,'base':BASES[answer['sourceFingerprint']]}
            except public.ProjectionError as error:answer={'refused':str(error)}
        elif arguments.operation=='request':
            try:
                raw=sys.stdin.buffer.read(24*1024*1024+1)
                if len(raw)>24*1024*1024:raise PublishError('request_oversize')
                envelope=json.loads(raw)
                publisher=Publisher(directory,inputs.config['hosted'],arguments.key)
                transport=Transport(inputs.config['hosted']['origin'],inputs.config['hosted']['repositoryId'],
                                    publisher.identity['publicId'],os.environ.get(inputs.config['hosted']['tokenEnv'],''))
                body=base64.b64decode(envelope['body'],validate=True) if envelope['body'] is not None else None
                answer={'ok':transport(envelope['method'],envelope['operation'],body,envelope['headers'])}
            except PublishError as error:answer={'error':error.code,'transient':error.transient}
        elif arguments.operation=='watch':watch(arguments,inputs);return 0
        elif arguments.operation=='start':answer=start(arguments,inputs)
        elif arguments.operation=='status':answer=status(directory,inputs.config['hosted'],arguments.key)
        elif arguments.operation=='stop':
            with lock(directory/CONTROL):stopped=stop(directory)
            answer={'state':'stopped' if stopped else 'not_running'}
        else:
            with lock(directory/CONTROL):atomic(directory/RETRY,{'nonce':secrets.token_hex(32),'resume':arguments.resume})
            answer=start(arguments,inputs)
        # The projection's own encoding, where it is loaded; a request child's answer needs no sorted keys.
        print(public.encode(answer).decode() if arguments.operation!='request' else json.dumps(answer));return 0
    except (PublishError,views.ConfigError,public.ProjectionError,render.review_state.StateError,OSError,ValueError,TypeError,KeyError):
        error=sys.exc_info()[1]
        code=error.code if isinstance(error,PublishError) else 'configuration_or_source_invalid'
        named={'name':error.name} if isinstance(error,PublishError) and error.name else {}
        print(json.dumps({'error':code,**named}));return 1

if __name__=='__main__':raise SystemExit(main())
