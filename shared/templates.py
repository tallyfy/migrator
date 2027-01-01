"""
Create a template in Tallyfy.

``POST /organizations/{org}/checklists`` refuses a template without a ``type`` or a
``title``, takes its description as ``summary``, and answers with the new template inside
``data``. It ignores steps, so each step is a request of its own, to
``/checklists/{id}/steps``. ``send`` is the client's own way to post, as in
``tallyfy_queries.py``.
"""

import logging
import time
from typing import Any, Dict, List

import requests

from shared.capture_shapes import normalize_captures
from shared.tallyfy_queries import Send, refusal_reason

logger = logging.getLogger(__name__)

LONGEST_TITLE = 250
LONGEST_STEP_TITLE = 600
STEP_TYPES = ('task', 'approval', 'expiring', 'email', 'expiring_email')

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
        **template,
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
    bodies = [_step_body(step) for step in steps]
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


def _step_body(step: Dict[str, Any]) -> Dict[str, Any]:
    """A step of a transformer, in the words of the API."""
    title = (step.get('name') or '').strip() or 'Untitled step'
    return {
        'title': title[:LONGEST_STEP_TITLE],
        'summary': step.get('description'),
        'step_type': step['type'] if step.get('type') in STEP_TYPES else 'task',
        'captures': normalize_captures([field for field in step.get('form_fields') or [] if field]),
    }
