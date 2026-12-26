"""The hosted line-map snapshot and stable source-cut guard.

The hosted page shows what the local live view shows, from the same record: the snapshot carries the same cut the
local page renders from, story, journal facts, files and left-open work included.
Attention notices travel without local process and checkout diagnostics. A configured secret's value anywhere in the cut, or a field under a
credential-named key, refuses the cut with a bounded code. A sibling delivery's hosted link is a read capability, so
it is left out and the page names the sibling without one. The byte, list and text bounds keep the snapshot within
what the service accepts. No scanner claims to recognize every secret someone may type. No network or subprocess is
used here. Callers supply the complete selected source inventory, including run inventory and review inputs, before
collecting from those sources.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import render  # noqa: E402

SCHEMA_PATH = Path(__file__).resolve().parents[1] / 'references/hosted-snapshot.schema.json'
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
MAX_BYTES = 16 * 1024 * 1024
MAX_SOURCE_BYTES = 128 * 1024 * 1024
# A text the schema's `value` bounds: past it, the cut keeps its start and says how long the record's is.
TEXT_BOUND = next(kind['maxLength'] for kind in SCHEMA['$defs']['value']['anyOf'] if kind.get('type') == 'string')
TEXT_KEPT = 65000
CREDENTIAL_KEY = re.compile(r'^(?:password|token|secret|api[_-]?key|credential|authorization|cookie)$', re.I)
# A file link's key: the commit and the reference as the note wrote it. The schema holds the rule, so the receiver keeps
# it too: a path that starts at the root or climbs out of the tree with a `.` or `..` segment never names a file in it.
FILE_KEY = re.compile(SCHEMA['properties']['links']['properties']['files']['propertyNames']['pattern'])
# A program hub's cut, for the hosted viewer's /p/ page: its own closed contract.
PROGRAM_SCHEMA_PATH = Path(__file__).resolve().parents[1] / 'references/hosted-program-snapshot.schema.json'
PROGRAM_SCHEMA = json.loads(PROGRAM_SCHEMA_PATH.read_text(encoding='utf-8'))


class ProjectionError(ValueError):
    """A safe bounded code; never includes rejected source values."""


class SourceChanged(ProjectionError):
    """The source moved while being collected; discard and retry a fresh cut."""


def _resolve(schema: dict) -> dict:
    while '$ref' in schema:
        schema = SCHEMA['$defs'][schema['$ref'].removeprefix('#/$defs/')]
    return schema


def _typed(value, kind):
    return {'null': lambda: value is None, 'object': lambda: isinstance(value, dict),
            'array': lambda: isinstance(value, list), 'string': lambda: isinstance(value, str),
            'boolean': lambda: type(value) is bool,
            'integer': lambda: type(value) is int and abs(value) <= 2**53 - 1,
            'number': lambda: type(value) in (int, float) and math.isfinite(value) and abs(value) <= 2**53 - 1}[kind]()


def _check(value, schema):
    """The closed schema's small standard-library subset, mirrored by JSON Schema in service tests."""
    schema = _resolve(schema)
    for keyword in ('anyOf', 'oneOf'):
        if keyword in schema:
            matches, typed = 0, None
            for branch in schema[keyword]:
                try:
                    _check(value, branch)
                    matches += 1
                except ProjectionError as error:
                    # The branch for this value's type says why it failed: a credential field, a long text or list.
                    kinds = _resolve(branch).get('type')
                    if typed is None and kinds and any(_typed(value, kind) for kind in (kinds if isinstance(kinds, list) else [kinds])):
                        typed = error
            if not matches:
                raise ProjectionError(str(typed) if typed is not None else 'snapshot.schema')
            if keyword == 'oneOf' and matches != 1:
                raise ProjectionError('snapshot.schema')
    kinds = schema.get('type')
    if kinds and not any(_typed(value, kind) for kind in (kinds if isinstance(kinds, list) else [kinds])):
        raise ProjectionError('snapshot.type')
    if 'const' in schema and (value != schema['const'] or type(value) is not type(schema['const'])):
        raise ProjectionError('snapshot.const')
    if 'enum' in schema and value not in schema['enum']:
        raise ProjectionError('snapshot.enum')
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', MAX_BYTES):
            raise ProjectionError('snapshot.text_bound')
        if 'pattern' in schema and re.search(schema['pattern'], value) is None:
            raise ProjectionError('snapshot.pattern')
    elif type(value) in (int, float):
        if value < schema.get('minimum', -math.inf):
            raise ProjectionError('snapshot.number_bound')
    elif isinstance(value, list):
        if not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 10000):
            raise ProjectionError('snapshot.list_bound')
        if schema.get('uniqueItems') and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            raise ProjectionError('snapshot.duplicate')
        for entry in value:
            _check(entry, schema.get('items', {}))
    elif isinstance(value, dict) and ('properties' in schema or 'additionalProperties' in schema):
        if len(value) > schema.get('maxProperties', 10000) or not set(schema.get('required', [])) <= value.keys():
            raise ProjectionError('snapshot.object_bound')
        for key, entry in value.items():
            if not isinstance(key, str):
                raise ProjectionError('snapshot.key')
            if CREDENTIAL_KEY.fullmatch(key):
                raise ProjectionError('snapshot.credential_field')
            if 'propertyNames' in schema:
                _check(key, schema['propertyNames'])
            child = schema.get('properties', {}).get(key, schema.get('additionalProperties', False))
            if child is False:
                raise ProjectionError('snapshot.unknown_field')
            _check(entry, child)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, entry in value.items():
            yield key
            yield from _strings(entry)
    elif isinstance(value, list):
        for entry in value:
            yield from _strings(entry)


def _url(value, *, fragment=False):
    """An https address with a host and nothing else to it: no user, password, port other than 443 or query, and no
    fragment unless ``fragment``, which a file link uses to open its file at a line."""
    if not isinstance(value, str) or re.search(r'[\x00-\x20\x7f\\]', value):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password
                and url.port in (None, 443) and not url.query and (fragment or not url.fragment))
    except ValueError:
        return False


def _file_links(links: dict) -> dict:
    """The file links a hosted page may carry: each keyed by a reference inside the reviewed tree and opening an https
    address. Any other is left out, so one odd reference never costs the page its other links."""
    return {key: href for key, href in links.items()
            if isinstance(key, str) and FILE_KEY.fullmatch(key) and _url(href, fragment=True)}


def bounded(value):
    """`value` with each text past the schema's bound cut to its first `TEXT_KEPT` characters, saying how long the
    record's is. Keys stay whole: one past its own bound still refuses the cut.

    The cut never ends inside a run of non-whitespace: a run the cut would split goes whole, so a configured secret,
    which has no whitespace in it, is never kept in part, and the publisher's check on whole secrets covers the rest."""
    if isinstance(value, str):
        if len(value) <= TEXT_BOUND:
            return value
        end = TEXT_KEPT
        while end and not value[end].isspace() and not value[end - 1].isspace():
            end -= 1
        kept = value[:end]
        said = f'… ({len(value):,} characters; the record holds them whole)'
        return f'{kept.rstrip()} {said}' if kept.strip() else said
    if isinstance(value, dict):
        return {key: bounded(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [bounded(entry) for entry in value]
    return value


def encode(value: dict) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'), sort_keys=True).encode('utf-8')
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise ProjectionError('snapshot.json') from error


def validate(value: object, *, secret_values=()) -> None:
    """Validate an upload before sending; the receiver independently enforces this contract, all but the secrets."""
    secret_values = tuple(secret_values)
    if len(encode(value)) > MAX_BYTES:
        raise ProjectionError('snapshot.byte_bound')
    try:
        _check(value, SCHEMA)
        if secret_values and any(secret and secret in text for text in _strings(value) for secret in secret_values):
            raise ProjectionError('snapshot.configured_secret')
        links = value['links']
        urls = [*links['issues'].values(), *links['commits'].values(),
                *(row['href'] for row in links['changes'].values())]
        if not all(_url(url) for url in urls):
            raise ProjectionError('snapshot.unsafe_link')
        files = links.get('files', {})
        if not all(FILE_KEY.fullmatch(key) and _url(href, fragment=True) for key, href in files.items()):
            raise ProjectionError('snapshot.unsafe_link')
        program = value['view'].get('program')
        if program is not None:
            # The hub, and each neighbour and member it links: hosted pages over https alone.
            steps = [program.get('previous'), program.get('next'), *program.get('members', [])]
            hrefs = [program['href'], *(step['href'] for step in steps if step is not None and step['href'] is not None)]
            if not all(_url(href) for href in hrefs):
                raise ProjectionError('snapshot.unsafe_link')
    except (RecursionError, KeyError, TypeError) as error:
        raise ProjectionError('snapshot.structure') from error


def validate_program(value: object, *, secret_values=()) -> None:
    """Validate a program hub's cut before sending, as `validate` does a delivery's: its bound, its closed contract,
    the configured secrets, and every member link a hosted delivery page over https."""
    secret_values = tuple(secret_values)
    if len(encode(value)) > MAX_BYTES:
        raise ProjectionError('snapshot.byte_bound')
    try:
        _check(value, PROGRAM_SCHEMA)
        if secret_values and any(secret and secret in text for text in _strings(value) for secret in secret_values):
            raise ProjectionError('snapshot.configured_secret')
        if not all(line['href'] is None or _url(line['href']) for line in value['lines']):
            raise ProjectionError('snapshot.unsafe_link')
    except (RecursionError, KeyError, TypeError) as error:
        raise ProjectionError('snapshot.structure') from error


def card_page(line: dict) -> str | None:
    """The hosted page a line read from a member's card names: the preview's while it is planning, the delivery's
    after. A card's page is public, as the page itself is."""
    found = line.get('found') or {}
    return found.get('page') if found.get('source') == 'card' and isinstance(found.get('page'), str) else None


def project_program(doc: dict, drawn: dict, hosted: dict, *, source_fingerprint: str, secret_values=(),
                    machine: dict | None = None) -> dict:
    """A program hub's public cut from its document as the hub reads it (`render.refreshed_program`), what each line
    draws (`render.program_lines`), and `hosted`, {member key: its hosted delivery page}, holding only the members
    whose hosted identity this publisher holds. A member read from its card opens the page its card names, which is
    newer than its row's link; a member from another repository otherwise opens the hosted page its row in the
    program plan links. Where each member was found stays as its kind alone, and no local address reaches the cut: a
    line opens a member's hosted page or nothing. Each line carries its health marks, and `listed: false` when no Epics
    row names it, and the program its closed count, attention list, membership and release readiness: a document an
    earlier build wrote, without them, gives its closed count, an empty list and neither of the others. Readiness holds
    branch names, plan paths, build ids and an error's last line: free text, left out where it names a local address,
    that passes the configured-secret check with the rest of the cut. `machine` is the hub's own block
    (`render.program_machine`), cut to what may leave the machine, with the members' stories the lines draw. It is part
    of the fingerprint only as cut, so a reading that says the same is the same cut."""
    sheet = render._program_model().program_state
    lines = []
    for line in doc['lines']:
        stories = (drawn.get(str(line['row'])) or {}).get('stories') or []
        lines.append({'row': line['row'], 'key': line['key'], 'title': line['title'], 'scope': line['scope'],
                      'dependsOn': list(line['dependsOn']), 'cutFrom': line['cutFrom'], 'member': line['member'],
                      **({'listed': False} if line.get('listed') is False else {}),
                      'source': line['found']['source'], 'state': line['state'],
                      'marks': [dict(mark) for mark in line.get('marks') or []],
                      'stops': line['stops'], 'release': line['release'], 'from': line['from'], 'dashed': line['dashed'],
                      'repository': line.get('repository'), 'group': line.get('group'),
                      'waitingOn': line.get('waitingOn'),
                      **({'followUp': dict(line['followUp'])} if isinstance(line.get('followUp'), dict) else {}),
                      'stories': [{**{name: story[name] for name in ('subject', 'title', 'lane', 'landed', 'landedAt')},
                                   'handed': story.get('handed') is True} for story in stories],
                      # The lanes' runs going now, left out when none goes, so a cut with none is an older service's too.
                      **({'runs': copy.deepcopy(going)} if (going := (drawn.get(str(line['row'])) or {}).get('runs')) else {}),
                      'href': (hosted.get(line['key']) or card_page(line) or line.get('hosted')) if line['key']
                      else None})
    program = doc['program']
    machine = None if program['state'] == 'Complete' else _public_machine(
        machine, {story['subject'] for line in lines for story in line['stories']})
    if machine is not None:
        source_fingerprint = hashlib.sha256(encode([source_fingerprint, machine])).hexdigest()
    value = copy.deepcopy({'schemaVersion': PROGRAM_SCHEMA['properties']['schemaVersion']['const'],
                           'sourceFingerprint': source_fingerprint,
                           'program': {name: program[name] for name in ('name', 'folder', 'default', 'state', 'headline', 'note')}
                           | {'updated': doc['updated'], 'repository': program.get('repository'),
                              'closed': program.get('closed') or sheet.closed_count(doc['lines']),
                              'attention': program.get('attention') or {'needs': [], 'waiting': []},
                              **({'membership': program['membership']} if 'membership' in program else {}),
                              **({'ready': program['ready']} if 'ready' in program else {})},
                           'lines': lines, 'warnings': list(doc['warnings']),
                           **({'machine': machine} if machine is not None else {})})
    _public_program_attention(value['program'], value['lines'])
    _public_ready(value['program'])
    validate_program(value, secret_values=secret_values)
    return value


def _without_capabilities(value: dict) -> None:
    """Leave out each sibling delivery's hosted link: anyone holding it can read that delivery. The link goes from the
    sibling's row, its group and the journal entry that added it, and anywhere else the cut repeats it, the sibling's
    name stands in its place."""
    document = value.get('document') if isinstance(value.get('document'), dict) else {}
    state = document.get('state') if isinstance(document.get('state'), dict) else {}
    across = document.get('across') if isinstance(document.get('across'), dict) else {}
    holders = [row for rows in (state.get('siblings'), across.get('groups')) if isinstance(rows, list)
               for row in rows if isinstance(row, dict)]
    holders += [entry['data'] for entry in document.get('journal') or []
                if isinstance(entry, dict) and entry.get('kind') == 'sibling.added' and isinstance(entry.get('data'), dict)]
    names = {}
    for row in holders:
        link = row.get('link')
        if isinstance(link, str) and link:
            names[link] = str(row.get('name') or row.get('sibling') or 'the sibling')

    if not names:
        return
    omit_links = {id(row) for row in holders}
    # The reader can clip an address at character 599. Start at the known read path, even inside a
    # redirect or next to another Markdown link. The host and its homepage are public.
    addresses = [(link[:-64], link[-64:], name) for link, name in names.items()
                 if re.search(r'/d/[a-f0-9]{64}$', link)]
    paths = '|'.join(sorted({re.escape(path) for path, _, _ in addresses}))
    clipped = re.compile(r'(?:' + paths + r')[a-f0-9]{1,63}(?= ?…)')

    def sibling(matches, original):
        if not matches:
            return original
        return matches[0] if len(matches) == 1 else 'the sibling'

    def replace_prefix(match):
        return sibling([name for link, name in names.items() if link.startswith(match[0])], match[0])

    # The old writer spliced in the last 31 characters. A final " ." left a space that the
    # plan stripped. Adding an ordinal could trim up to five characters from the excerpt.
    excerpt = re.compile(r'(?<=… )(?:(?P<numbered>\S{26,31})(?= \(\d+\))|\S{30,31}(?!\w))')
    value['plan'] = copy.deepcopy(value.get('plan'))
    plan = (value['plan'] or {}).get('plan') or {}
    versions = (plan, plan.get('approved', {}).get('snapshot', {}))
    # Bind the actual record and plan rows, and each confirmation's evidence, to their outcome.
    # The record lacks plan coverage and older confirmations can carry just one identifier.
    outcomes = {}
    for entry in document.get('journal') or []:
        if isinstance(entry, dict) and entry.get('kind') == 'finish.met' and isinstance(entry.get('data'), dict):
            data = entry['data']
            outcome = data.get('finish') or entry.get('subject')
            if isinstance(outcome, str):
                outcomes[id(data)] = outcome

    # Prefer what the original words establish. A public route and a private link followed by
    # a route can leave identical-looking endings, so check the whole address before guessing.
    original, public_endings = {}, {}
    for source in (state, *versions):
        for line in source.get('finish') or []:
            if not isinstance(line, dict) or not isinstance(line.get('id'), str):
                continue
            outcomes[id(line)] = line['id']
            text = ' '.join(str(line.get('text') or '').split()).removesuffix('.')
            tail = text[-31:].rstrip()
            for link, name in names.items():
                _, found, after = text.rpartition(link)
                if found and len(after) < 31:
                    original.setdefault(tail, set()).add(name + after.rstrip())
                    break
            else:
                if clipped.sub(replace_prefix, text).rstrip().endswith(tail):
                    public_endings.setdefault(line['id'], set()).add(tail.partition(' ')[2] or tail)

    def replace_excerpt(match, outcome):
        tail = match[0]
        endings = public_endings.get(outcome, ())
        # Numbered titles retain a prefix of the original ending. The wording resolves
        # ambiguous short matches but cannot make a known private identifier public.
        public = (any(ending.startswith(tail) for ending in endings) if match['numbered']
                  else tail in endings or tail[:30] in endings)
        # A closing quote or punctuation can follow a trimmed title with no intervening space.
        # Match the complete recorded ending first and leave surrounding prose unchanged.
        if not public:
            for width in (31, 30):
                recorded = original.get(tail[:width])
                if recorded:
                    if len(recorded) == 1:
                        return next(iter(recorded)) + tail[width:]
                    break
        if tail.endswith('…') or len(tail) < 31:
            # A path can reach the excerpt only if the reader already clipped the 64-character id.
            part = tail.removesuffix('…')
            path, slash, digits = part.rpartition('/')
            if slash:
                matches = [name for address, key, name in addresses
                           if digits and address.endswith(path + slash) and key.startswith(digits)]
            else:
                matches = [name for _, key, name in addresses if digits in key]
            if matches:
                return sibling(matches, part) + tail[len(part):]
        # A query, fragment or further path can leave just one character of the known ending.
        # Without a URL delimiter require at least the seven digits that could become a forge link.
        for end in range(len(tail), 0, -1):
            if end < 7 and (public or not tail[end:].startswith(('?', '#', '/'))):
                continue
            matches = [name for _, key, name in addresses if key.endswith(tail[:end])]
            if matches:
                return sibling(matches, tail) + tail[end:]
        return tail

    def without_excerpts(text, outcome):
        if '…' not in text or not addresses:
            return text
        return excerpt.sub(lambda match: replace_excerpt(match, outcome), clipped.sub(replace_prefix, text))

    def replace_links(text):
        for link, name in names.items():
            text = text.replace(link, name)
        return text

    titles = {}
    for source in versions:
        for line in source.get('finish', []):
            # An authored title can include a complete link. Keep the words on either side of it.
            outcome = outcomes.get(id(line))
            label = replace_links(line.get('label', '')).strip()
            safe = without_excerpts(label, outcome)
            if safe != label:
                words = without_excerpts(replace_links((line.get('text') or '').strip()), outcome) or safe
                line['label'] = words if len(words) <= 80 else (words[:80].rpartition(' ')[0] or words[:79]) + '…'
                titles.setdefault(outcome, {}).setdefault(label, line['label'])

    def scrub(node, outcome=None):
        if isinstance(node, str):
            text = replace_links(node)
            # Resolve a quotation against its own outcome. A numbered title can contain the
            # whole name of a different one. Prefer a complete match across both plan versions.
            if '…' in text and outcome in titles:
                for title in sorted(titles[outcome], key=len, reverse=True):
                    if title in text:
                        text = text.replace(title, titles[outcome][title])
                        break
            return without_excerpts(text, outcome)
        if isinstance(node, list):
            return [scrub(entry, outcome) for entry in node]
        if isinstance(node, dict):
            outcome = outcomes.get(id(node), outcome)
            return {scrub(key): scrub(entry, outcome) for key, entry in node.items()
                    if key != 'link' or id(node) not in omit_links}
        return node

    value.update(scrub(value))


def _without_merge_nonces(document: dict) -> dict:
    """The record less each base merge authorization's `token`: the nonce its merge commit carries. It is no credential,
    but the name is one, and no view draws it, so it is left out rather than refusing every cut after a base merge. It
    goes before the links are worked out, so it is not taken for a commit either."""
    journal = document.get('journal') if isinstance(document.get('journal'), list) else None
    if not journal or not any(isinstance(entry, dict) and entry.get('kind') == 'base.merge.authorized' for entry in journal):
        return document
    entries = []
    for entry in journal:
        if isinstance(entry, dict) and entry.get('kind') == 'base.merge.authorized' and isinstance(entry.get('data'), dict):
            entry = {**entry, 'data': {key: fact for key, fact in entry['data'].items() if key != 'token'}}
        entries.append(entry)
    return {**document, 'journal': entries}


# Attention is assembled on the supervisor's machine. Its status is public.
# A diagnostic can be repeated in a role's words or a program's derived headline.
# Only the documented lead-wait examples may name these temporary files.
# Match a whole argument, including paired quotes. Sentence punctuation
# cannot excuse the prefix of a directory, a suffix or another command.
_WAIT_EXAMPLE = r'/tmp/(?:wait|status|example)\.json'
_TEMP_OUTPUT = re.compile(
    r'(?:^|:[ \t]+)(?:python3 -B \.agent-skills/current/skills/run-delivery/scripts/run_delivery\.py '
    r'(?:--delivery [\w.-]+ )?)?lead-wait(?:[ \t]+--follow)?(?:[ \t]+--after(?:=|[ \t]+)[0-9]+)?[ \t]+'
    rf'''(?:(["'])--output={_WAIT_EXAMPLE}\1|--output(?:=|[ \t]+)(["']?){_WAIT_EXAMPLE}\2)'''
    r'(?=[.,;:!?)\]}\x60]*(?:\s|\Z))')
# A slash after a colon starts a path. Two after a colon introduce a URL.
# After a command flag, a single leading slash is enough. A file can be
# directly under the root, or the first directory can contain spaces.
_LOCAL_DETAIL = re.compile(
    r'(?:^|[\s(\[{\x60\'"=])/{1,2}[^/\s]+/|[:=][\'"]?/[^/\s]|'
    r'(?<![\w./\\-])--?[\w-]+[\'"]?(?:=|\s+)[\'"]?/|'
    r'(?<![\w./\\-])(?:[a-z]:[\\/]|\\\\|~/|file:/|/(?:Users|home|root|private|Volumes)/)|'
    r'(?:^|[\s\\/])\.orchestration[\\/]|(?:^|\W)pid[\s:=#]+\d+', re.IGNORECASE)

_SUPERVISOR_CHILDREN = {
    "the supervisor's serve": 'The merge queue',
    "the supervisor's collab": 'Delivery sync',
    "the supervisor's messaging": 'Message delivery',
}


def _local_detail(value):
    return isinstance(value, str) and _LOCAL_DETAIL.search(_TEMP_OUTPUT.sub(' ', value)) is not None


def _attention_fields(value):
    """Leave out a diagnostic wherever it appears, retaining unrelated public facts and role labels."""
    if isinstance(value, dict):
        return {key: _attention_fields(item) for key, item in value.items()
                if not _local_detail(key) and not _local_detail(item)}
    if isinstance(value, list):
        return [_attention_fields(item) for item in value if not _local_detail(item)]
    return value


def _notice_kind(row):
    """Before kinds were recorded these notices only had the supervisor's source and words."""
    if row.get('kind'):
        return row['kind']
    source = str(row.get('source', '')).replace('\\', '/')
    text = str(row.get('text', '')).lstrip()
    if source == 'compound-learning' or text.startswith('The compound-learning decision'):
        return 'compounding'
    # A known flake uses a comma instead of a colon before the diagnostic.
    if re.match(r'fullHealth failed(?: at [^\s,:]+)?:', text):
        return 'healthFailed'
    if source in _SUPERVISOR_CHILDREN or (text.startswith("The supervisor's ") and "won't stay up" in text):
        return 'flapping'
    if row.get('holding') is not True and row.get('who') in (None, '', 'lead') and (
            text.startswith('lead-suite running') or re.search(r'(?:^|/)suite/[^/]+/owner\.json$', source)):
        return 'suiteRunning'
    return None


def _public_need(row):
    if not isinstance(row, dict):
        return row
    kind = _notice_kind(row)
    safe = _attention_fields(row)
    if kind == 'suiteRunning':
        source, headline = 'lead-suite', "The lead's suite is running"
        why = 'It holds nothing up. The merge queue can continue.'
        clears = 'the run ends'
    elif kind == 'healthFailed':
        # The supervisor keeps only the last 300 characters of runner output.
        # Even a path whose root was cut away must stay in the local record.
        source, headline = 'fullHealth', 'The full health check failed'
        why = 'The lead must investigate the failure and fix it or record why it is flaky.'
        clears = 'the check passes on a later base commit or the lead resolves the failure'
    elif kind == 'compounding':
        source, headline = 'compound-learning', 'Decide whether to save a lesson from this delivery'
        why = 'Before closing, the lead must record a link to the lesson or explain why none is needed.'
        clears = 'the lead records the decision'
    elif kind == 'flapping':
        source = 'supervisor'
        process = _SUPERVISOR_CHILDREN.get(str(row.get('source')))
        if not process:
            process = next((name for prefix, name in _SUPERVISOR_CHILDREN.items()
                            if str(row.get('text', '')).lower().startswith(prefix + " won't stay up")), None)
        headline = f'{process} keeps stopping' if process else 'Updates keep stopping'
        why = 'The lead checks the supervisor log and restores the failing process.'
        clears = 'the process stays running'
    else:
        # Keep safe wording supplied by the producer. An error instead of an action
        # can contain a local diagnostic even for a kind unknown to this reader.
        for key, fallback in (('source', 'supervisor'), ('text', 'Review this item in the local delivery record.'),
                              ('clears', 'Check the local record for what clears this item.')):
            if key in row and key not in safe:
                safe[key] = fallback
        return safe

    # Do not try to slice a filename out of prose. The renderer may already have
    # clipped it, and each shared seat has its own copy of the sentence.
    notice = {key: safe[key] for key in (*render.NEED_FACTS, 'blocker') if key in safe}
    holding = safe.get('holding')
    role = safe.get('who')
    notice.update(kind=kind, source=source, who=role if isinstance(role, str) and role else 'lead',
                  holding=holding if isinstance(holding, bool) else kind != 'suiteRunning',
                  text=f'{headline}. {why}', clears=clears)
    if not isinstance(notice.get('since'), str) or not render._MOMENT.fullmatch(notice['since']):
        notice.pop('since', None)
    for key in render.NEED_WORDINGS:
        if key == 'said' or key in row:
            words = safe.get(key)
            who = words.get('who') if isinstance(words, dict) else None
            notice[key] = dict(headline=headline, why=why, who=who or notice['who'].capitalize(),
                               clears=f'Clears when {clears}.')
    return notice


def _public_needs(needs):
    if not isinstance(needs, dict):
        return needs
    safe = _attention_fields({key: value for key, value in needs.items() if key != 'items'})
    items = needs.get('items')
    if isinstance(items, list):
        safe['items'] = [_public_need(item) for item in items if not _local_detail(item)]
    elif 'items' in needs and not _local_detail(items):
        safe['items'] = _attention_fields(items)
    return safe


def _public_results(results):
    """A lane run's results less each failing test's id that names a place on this machine, counted under `more`."""
    kept = []
    for result in results if isinstance(results, list) else []:
        if isinstance(result, dict) and isinstance(result.get('failing'), list):
            names = [name for name in result['failing'] if not _local_detail(name)]
            hidden = len(result['failing']) - len(names)
            result = {key: value for key, value in result.items() if key != 'failing' or names}
            if names:
                result['failing'] = names
            if hidden:
                result['more'] = (result['more'] if type(result.get('more')) is int else 0) + hidden
        kept.append(result)
    return kept


def _public_lane_runs(runs):
    """The lanes' runs going now, as `render.read_lane_runs_block` cut them, with their public results."""
    return None if runs is None else {story: {**run, 'results': _public_results(run.get('results'))} for story, run in runs.items()}


# A figure is told to the nearest whole load and half gigabyte, so a machine doing the same work is the same cut.
SWAP_STEP = 2 ** 29


def _public_machine(machine, stories):
    """The machine as a hosted page may tell it, from the local pages' own block (`render.read_machine_block`): slots,
    capacity, load, cores and swap, the page's own claims by those of `stories` they name, and any other claim as the
    slots it takes, all of them for one that has the machine to itself, in its place in line. Built from what is named here, so nothing a claim comes to hold later leaves
    the machine by default. None when nothing runs or waits."""
    if not isinstance(machine, dict):
        return None
    if 'unavailable' in machine:
        return {'unavailable': True}
    if not machine['running'] and not machine['waiting']:
        return None

    def claim(one, *times):
        if one.get('ours') is not True:
            return {'slots': max(one['slots'], machine['capacity']) if one.get('exclusive') is True else one['slots']}
        named = one.get('stories') or [one.get('story')]
        return {'ours': True, 'stories': [story for story in named if story in stories], 'slots': one['slots'],
                'exclusive': one.get('exclusive') is True, **{name: one.get(name) for name in times}}

    load, swap = machine.get('load'), machine.get('swapUsedBytes')
    running = [claim(one, 'startedAt', 'expectedEnd', 'usualSeconds') for one in machine['running']]
    return {'capacity': machine['capacity'], 'used': sum(one['slots'] for one in running), 'load': None if load is None else round(load),
            'cores': machine.get('cores'), 'swapUsedBytes': None if swap is None else round(swap / SWAP_STEP) * SWAP_STEP,
            'running': running,
            'waiting': [claim(one, 'enqueuedAt') for one in machine['waiting']]}


def _with_public_runs(document):
    """The document with each ended lane run's entry carrying its public results alone."""
    journal = document.get('journal')
    if not isinstance(journal, list):
        return document
    return {**document, 'journal': [
        {**entry, 'data': {**entry['data'], 'results': _public_results(entry['data'].get('results'))}}
        if isinstance(entry, dict) and entry.get('kind') == 'lane.run.finished' and isinstance(entry.get('data'), dict)
        else entry for entry in journal]}


def _public_ready(program):
    """A failed build's or suite's last line is free text: one naming a local address keeps its item, without the line."""
    ready = program.get('ready')
    if not isinstance(ready, dict):
        return
    for item in ready.get('items') or []:
        if isinstance(item, dict) and _local_detail(item.get('why')):
            item['why'] = None


def _public_program_attention(program, lines):
    """The hub copies a need into its own headline and waiting parties onto the member lines."""
    attention = program['attention']
    headline = ' '.join(program['headline'].split())
    # Mirror program_state's first question on a running line. A closed line's
    # ship request may come first in attention. The two copies of the question
    # may differ because only the list normalizes whitespace and clips the text.
    first = {}
    for row in attention['needs']:
        for number in row['rows']:
            first.setdefault(number, row)
    asking = next((line['row'] for line in lines if line['state'] == 'Needs you' and line['row'] in first), None)
    prefix = re.match(r'Line ([1-9][0-9]*) needs you:\s*', headline)
    known = prefix and prefix[1] == str(asking)
    # Older cuts may only have the headline, without the attention list.
    question = headline[prefix.end():] if prefix else headline
    replace_headline = _local_detail(headline) or _notice_kind({'text': question}) == 'healthFailed'
    for row in attention['needs']:
        if _local_detail(row['text']) or _notice_kind(row) == 'healthFailed':
            if row is first.get(asking):
                replace_headline = True
            row['text'] = _public_need(row)['text']
        for key in ('since', 'kind'):
            if _local_detail(row[key]):
                row[key] = None
    if replace_headline:
        program['headline'] = (f"Line {asking} needs your attention." if known else
                               'Check the local program for the next decision.')
    if _local_detail(program['note']):
        program['note'] = None

    # Keep distinct waits distinct and use the same names in both copies.
    names = dict.fromkeys(row['party'] for row in attention['waiting'])
    names.update(dict.fromkeys(name for line in lines for name in line.get('waitingOn') or []))
    aliases = {}
    number = 0
    for name in names:
        if _local_detail(name):
            number += 1
            while f'Local dependency {number}' in names:
                number += 1
            aliases[name] = f'Local dependency {number}'
    for row in attention['waiting']:
        row['party'] = aliases.get(row['party'], row['party'])
        if _local_detail(row['since']):
            row['since'] = None
    for line in lines:
        if line['waitingOn']:
            line['waitingOn'] = [aliases.get(name, name) for name in line['waitingOn']]


def project(document: dict, runs: dict, config: dict, *, source_fingerprint: str, plan: dict | None = None,
            needs: dict | None = None, files: dict | None = None, repository: Path | None = None,
            secret_values=(), program: dict | None = None, lane_runs: dict | None = None,
            machine: dict | None = None) -> dict:
    """The cut the local live view renders from, for one current delivery, less the credentials. It never carries
    history: the hosted page has none to link to. `program`, {name, href}, is the program hub it belongs to on the
    same viewer, as `view.program`. `machine` is the local page's own block, cut to what may leave the machine; a closed
    delivery's cut has none."""
    state = document.get('state') if isinstance(document.get('state'), dict) else {}
    stories = {item['subject'] for name in ('queue', 'planned') for item in state.get(name) or []
               if isinstance(item, dict) and isinstance(item.get('subject'), str)}
    # Closed as the page reads it: work after a close reopens the delivery.
    last = [entry['kind'] for entry in document.get('journal') or []
            if isinstance(entry, dict) and entry.get('kind') in ('delivery.closed', *render.REOPENING)][-1:]
    machine = None if last == ['delivery.closed'] else _public_machine(machine, stories)
    document = _with_public_runs(_without_merge_nonces(document))
    needs = _public_needs(needs)
    named = render.named_runs(document)
    # A caller accidentally joining the local block to a summary must not publish it.
    def public_run(value):
        if not isinstance(value, dict):
            return value
        private = {"models", "attempts", "consultations", "disputes", "knownAttempts", "meters"}
        if "attempts" in value and "consultations" in value:
            private.update(("coverage", "delivery"))
        if value.get("schemaVersion") == "model-observations/1":
            private.update(("schemaVersion", "expected", "coverage", "pending", "conflicts"))
        return {key: fact for key, fact in value.items() if key not in private}
    selected = {key: public_run(value) for key, value in runs.items() if key in named}
    # Remove private links before narration and link discovery. A quoted fragment in confirmation evidence
    # can otherwise look like a commit id and get its own forge link, even after the text has been cleaned.
    sources = dict(document=document, runs=selected, config=config, plan=plan, needs=needs, files=files,
                   program=program, lane_runs=_public_lane_runs(lane_runs))
    _without_capabilities(sources)
    program = sources.pop('program')
    data = render.line_map_data(**sources, theme_key='hosted-delivery', history=None, repository=repository)
    # A review note's file reference opens its file on the forge, as on the local page, when the forge names a fileUrl
    # and the reference names one file in the reviewed tree. Without one the links hold no files at all.
    links = {key: value for key, value in data['links'].items() if key != 'files'}
    files = _file_links(data['links'].get('files') or {})
    if files:
        links['files'] = files
    data = {**data, 'links': links}
    if program is not None:
        kept = {name: program[name] for name in ('name', 'href', 'previous', 'next', 'members') if name in program}
        data = {**data, 'view': {**data['view'], 'program': copy.deepcopy(kept)}}
    if machine is not None:
        data = {**data, 'machine': machine}
    # A diagnostic past the bound would refuse every later cut, so the cut says how long it is; the record keeps it.
    value = bounded({'schemaVersion': SCHEMA['properties']['schemaVersion']['const'],
                     'sourceFingerprint': source_fingerprint, **copy.deepcopy(data)})
    validate(value, secret_values=secret_values)
    return value


def capture(root: Path, paths, collect, *, deadline_seconds: float = 60, secret_values=()) -> dict:
    """Collect only across an unchanged complete source inventory rooted under an approved root.

    ``paths`` is a fixed iterable, or a function returning the selected inventory
    each time (needed to detect added/deleted review or run inputs). Include absent
    fixed plan/needs paths. The collector must read fresh canonical sources and
    use bounded subprocess deadlines; no shared lock spans collection or I/O.
    The fingerprint includes bytes plus filesystem identity, so replacement with
    identical bytes during collection also invalidates the cut.
    """
    root = root.resolve(strict=True)
    started = time.monotonic()

    def inventory():
        entries, total = [], 0
        names = sorted(set(paths() if callable(paths) else paths))
        for name in names:
            relative = Path(name)
            if relative.is_absolute() or '..' in relative.parts:
                raise ProjectionError('source.path')
            path = root / relative
            if not path.resolve().is_relative_to(root):
                raise ProjectionError('source.path')
            try:
                stat = path.stat()
                if not path.is_file() or stat.st_size > MAX_SOURCE_BYTES - total:
                    raise ProjectionError('source.byte_bound')
                # No unbounded read if a writer grows the file between stat and read.
                with path.open('rb') as stream:
                    data = stream.read(MAX_SOURCE_BYTES - total + 1)
                total += len(data)
                if total > MAX_SOURCE_BYTES:
                    raise ProjectionError('source.byte_bound')
                entries.append([str(relative), stat.st_dev, stat.st_ino, stat.st_mtime_ns,
                                stat.st_ctime_ns, hashlib.sha256(data).hexdigest()])
            except FileNotFoundError:
                entries.append([str(relative), None])
            if time.monotonic() - started > deadline_seconds:
                raise SourceChanged('source.deadline')
        return entries

    before = inventory()
    value = collect()
    if inventory() != before or time.monotonic() - started > deadline_seconds:
        raise SourceChanged('source.changed')
    value['sourceFingerprint'] = hashlib.sha256(encode(before)).hexdigest()
    validate(value, secret_values=secret_values)
    return value
