"""
Create a template in Tallyfy.

``POST /organizations/{org}/checklists`` refuses a template without a ``type`` or a
``title``, takes its description as ``summary``, and answers with the new template inside
``data``. It ignores steps, so each step is a request of its own, to
``/checklists/{id}/steps``. ``send`` is the client's own way to post, as in
``tallyfy_queries.py``.
"""

import json
import logging
import re
import time
from typing import Any, Dict, Iterator, List, Tuple

import requests

from shared.capture_shapes import normalize_captures, read_capture
from shared.tallyfy_queries import Send, refusal_reason

logger = logging.getLogger(__name__)

LONGEST_TITLE = 250
LONGEST_STEP_TITLE = 600
# Tallyfy has an expiring_email too. It goes out with nobody looking at it, so no migrator sends one.
STEP_TYPES = ('task', 'approval', 'expiring', 'email')
# What else the transformers call a step that is a task in Tallyfy.
PLAIN_TASKS = (None, 'form', 'group', 'normal')
# Where a transformer puts the form fields of a step, and the kick-off fields of a template.
FIELD_KEYS = ('form_fields', 'fields', 'field')
KICKOFF_KEYS = ('prerun', 'kick_off_form', 'kickoff_form', 'field')
# What a template sends, and what goes to Tallyfy after it.
TEMPLATE_KEYS = ('name', 'title', 'description', 'summary', 'icon', 'steps', *KICKOFF_KEYS)
# Public often means the whole company in the source.
WAS_PUBLIC = (
    'The template was public in the source. In Tallyfy, everybody on the internet can read a public '
    'template, so it is not public now. You can change that in Tallyfy.')
# What the migrators note for themselves. Nobody misses it in Tallyfy.
NOTES = frozenset({'metadata', 'vendor_metadata', 'pipefy_metadata', 'phase_metadata', 'alias'})
# The same of a template, a step or a field. Deeper down, such as in a rule, these words come from the source.
BOOKKEEPING = NOTES | {
    'id', 'order', 'position', 'external_ref', 'external_source', 'external_type', 'is_template', 'version', 'created_at',
    'updated_at', 'created_by', 'organization_id', 'migrated_at', 'bpmn_ref', 'bpmn_source',
}
# What such a key holds can open somebody's account, and the log is no place for it. An "author" is no secret.
SECRET = re.compile(
    r'secret|token(?!i[sz])|pass(w|phrase|code)|\bpass\b|pwd|credential|header|auth(?!or(?!i[sz]))|bearer|cookie|hmac|'
    r'signature\b|(api|access|private|signing|shared|subscription|encryption)[ _-]?key', re.I)
# A key and its value inside a text, such as "auth": "x" in the body of a webhook, or auth=x.
PAIR = re.compile(r'("[^"]*"\s*:\s*|(?<![\w-])[\w-]+=)("(?:[^"\\]|\\.)*"|[^\s&"{\[]+)')
NOT_SHOWN = 'It is not shown here, because it can hold a password.'
REST_NOT_SHOWN = ' (The rest is not shown here, because it can hold a password.)'
# What a transformer writes when the source says nothing about it.
UNSAID = (
    ('assigned_to', 'process_owner'), ('assignees_form', 'process_owner'), ('assignees_form', 'assigned_member'),
    ('status', 'active'),
)
# Everybody can do this in Tallyfy, so it is only worth a word when the source forbids it.
ALWAYS_ON = frozenset({
    'allow_comments', 'allow_attachments', 'auto_save', 'save_draft', 'validation_on_submit', 'is_editable',
    'allow_decimals', 'allow_add_rows', 'allow_delete_rows', 'is_required', 'sequential', 'show_in_summary',
    'notify_on_complete',
})
# Only the source says this, so it is worth a word in both cases.
SWITCHES = ('value', 'active', 'is_active', 'enabled')
# Where the number 0 says something, and isn't only what a transformer writes.
LIMITS = ('default_value', 'value', 'min', 'max', 'min_value', 'max_value')

# How often a request goes out when Tallyfy gets too many, and the seconds between two tries.
TRIES = 5
USUAL_WAIT = 60
LONGEST_WAIT = 300


class IncompleteTemplate(Exception):
    """The template is in Tallyfy, and some of its steps are not, or it has none."""


def post_template(send: Send, template: Dict[str, Any]) -> Dict[str, Any]:
    """Creates the template and returns what Tallyfy made, with its id."""
    title = (template.get('title') or '').strip() or 'Untitled'
    return _post(send, '/checklists', {
        'summary': template.get('description'),
        **{key: template[key] for key in ('summary', 'icon', 'prerun') if key in template},
        'type': 'procedure',
        'title': title[:LONGEST_TITLE],
    })['data']


def post_template_with_steps(send: Send, template: Dict[str, Any], steps: List[Dict[str, Any]],
                             incomplete: List[Dict[str, str]]) -> Dict[str, Any]:
    """Creates the template, then its steps one by one in their order.

    A step that fails doesn't stop the steps after it. It goes on the list ``incomplete``,
    and the call ends with IncompleteTemplate. The same happens when there are no steps at
    all. The template stays in Tallyfy, so that somebody can look at it.
    """
    bodies = [step_body(step) for step in _in_one_row(steps)]
    created = post_template(send, template)
    failed = [] if bodies else [('', 'The source gave no steps for it.')]
    for body in bodies:
        try:
            _post(send, f"/checklists/{created['id']}/steps", {**body, 'checklist_id': created['id']})
        except requests.RequestException as error:
            failed.append((body['title'], refusal_reason(error)))
    if failed:
        incomplete.extend({'template': created['title'], 'step': step, 'reason': reason} for step, reason in failed)
        reasons = ' '.join(f'Step "{step}": {reason}' if step else reason for step, reason in failed)
        raise IncompleteTemplate(f'The template "{created["title"]}" is in Tallyfy, but it is incomplete. {reasons}')
    return created


def _post(send: Send, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Posts, and posts again after a wait when Tallyfy got too many requests.

    Tallyfy did nothing with the request it refused this way, so nothing is made twice.
    """
    for _ in range(TRIES - 1):
        try:
            return send(path, body)
        except requests.HTTPError as error:
            asked = error.response.headers.get('Retry-After', '')
            wait = int(asked) if asked.isdigit() else USUAL_WAIT
            if error.response.status_code != 429 or wait > LONGEST_WAIT:
                raise
            logger.warning(f'Tallyfy got too many requests. Trying again in {wait} seconds.')
            time.sleep(wait)
    return send(path, body)


def step_body(step: Dict[str, Any]) -> Dict[str, Any]:
    """A step of a transformer, in the words of the API."""
    return _read_step(step)[0]


def left_out(template: Dict[str, Any], steps: List[Dict[str, Any]],
             fields: List[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """Names what a transformer wrote and Tallyfy doesn't get, for the log and the report.

    ``fields`` are the kick-off fields. There is one entry for the template, for each step and
    for each field that misses something. Somebody has to add these parts by hand, so their
    values are in it too. A run that stops midway has only the log.
    """
    name = template.get('name') or template.get('title') or ''
    rest = {key: value for key, value in template.items() if key not in TEMPLATE_KEYS}
    if rest.get('is_public'):
        rest['is_public'] = WAS_PUBLIC
    found = [('', '', {**rest, 'title': name if len(name) > LONGEST_TITLE else None})]
    found += [('', *_rest_of_field(field)) for field in fields]
    for step in _in_one_row(steps):
        body, rest = _read_step(step)
        found.append((body['title'], '', rest))
        found += [(body['title'], *_rest_of_field(field)) for field in _fields_of(step)]
    named = [
        {'template': name, 'step': step, 'field': field, 'parts': parts}
        for step, field, rest in found for parts in [_content(rest)] if parts]
    for entry in named:
        logger.warning(f'Left out: {json.dumps(entry, default=str)}')
    return named


def _in_one_row(steps: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    """The steps of a group come right after it, because Tallyfy has no step inside a step."""
    for step in steps:
        yield {key: value for key, value in step.items() if key != 'steps'}
        yield from _in_one_row(step.get('steps') or [])


def _read_step(step: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The request for a step, and what it has no place for."""
    rest = dict(step)
    title = (rest.pop('name', None) or rest.pop('title', None) or '').strip() or 'Untitled step'
    kind = rest.pop('type', None) or rest.pop('task_type', None)
    body = {
        'title': title[:LONGEST_STEP_TITLE],
        'summary': rest.pop('description', None),
        'step_type': kind if kind in STEP_TYPES else 'task',
        'captures': normalize_captures(_fields_of(step)),
    }
    for key in FIELD_KEYS:
        rest.pop(key, None)
    if kind not in STEP_TYPES + PLAIN_TASKS:
        rest['type'] = kind
    if body['title'] != title:
        rest['title'] = title
    return body, rest


def _fields_of(step: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [field for key in FIELD_KEYS for field in step.get(key) or [] if field]


def _rest_of_field(field: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    body, rest = read_capture(field)
    return body['label'], rest


def _content(value: Any, inside: bool = False, by_label: bool = False) -> Any:
    """The value without its empty parts, without secrets, and without what only the migrator needs.

    ``inside`` is true for what stands inside a part of a template, a step or a field.
    ``by_label`` is true when the keys are the labels of options or columns.
    """
    if isinstance(value, dict):
        kept = {
            key: _content(part, True, key in ('more_about_options', 'more_about_columns'))
            for key, part in value.items() if key not in (NOTES if inside else BOOKKEEPING)}
        # A webhook can also have a list of names with their values.
        name = ' '.join(str(part) for key, part in value.items() if str(key).lower() in ('name', 'key'))
        return {
            key: NOT_SHOWN if not by_label and SECRET.search(name if str(key).lower() == 'value' else str(key)) else part
            for key, part in kept.items() if _says_something(key, part, inside)}
    if isinstance(value, (list, tuple)):
        return [part for part in (_content(part, True) for part in value) if part not in (None, '', [], {})]
    if isinstance(value, str):
        return _without_password(value)
    return value


def _without_password(text: str) -> str:
    """The text without what can be a secret. An address alone keeps only its place and its path."""
    shown = re.sub(r'(?<=://)[^\s/?#]*@', '', text)
    if re.fullmatch(r'\s*\w+://\S+\s*', shown):
        shown = shown.split('?')[0]
    shown = PAIR.sub(lambda pair: pair[1] + '...' if SECRET.search(pair[1]) else pair[0], shown)
    return shown if shown == text else shown + REST_NOT_SHOWN


def _says_something(key: str, part: Any, inside: bool) -> bool:
    if (key, part) in UNSAID and not inside:
        return False
    if isinstance(part, bool):
        return str(key).lower() in SWITCHES or part != (key in ALWAYS_ON)
    if part == 0:
        return inside or key in LIMITS
    return bool(part)
