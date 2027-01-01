"""
Create a template in Tallyfy.

``POST /organizations/{org}/checklists`` refuses a template without a ``type`` or a
``title``, takes its description as ``summary``, and answers with the new template inside
``data``. It ignores steps, so each step is a request of its own, to
``/checklists/{id}/steps``. ``send`` is the client's own way to post, as in
``tallyfy_queries.py``.
"""

from typing import Any, Dict, List

import requests

from shared.capture_shapes import normalize_captures
from shared.tallyfy_queries import Send, refusal_reason

LONGEST_TITLE = 250
LONGEST_STEP_TITLE = 600
STEP_TYPES = ('task', 'approval', 'expiring', 'email', 'expiring_email')


class IncompleteTemplate(Exception):
    """The template is in Tallyfy, without the steps that Tallyfy refused."""


def post_template(send: Send, template: Dict[str, Any]) -> Dict[str, Any]:
    """Creates the template and returns what Tallyfy made, with its id."""
    title = (template.get('title') or '').strip() or 'Untitled'
    return send('/checklists', {
        'summary': template.get('description'),
        **template,
        'type': 'procedure',
        'title': title[:LONGEST_TITLE],
    })['data']


def post_template_with_steps(send: Send, template: Dict[str, Any], steps: List[Dict[str, Any]],
                             incomplete: List[Dict[str, str]]) -> Dict[str, Any]:
    """Creates the template, then its steps one by one in their order.

    A refused step doesn't stop the steps after it. It goes on the list ``incomplete``,
    and the call ends with IncompleteTemplate. The template stays in Tallyfy, so that
    somebody can look at it.
    """
    bodies = [_step_body(step) for step in steps]
    created = post_template(send, template)
    refused = []
    for body in bodies:
        try:
            send(f"/checklists/{created['id']}/steps", {**body, 'checklist_id': created['id']})
        except requests.RequestException as error:
            refused.append({'template': created['title'], 'step': body['title'], 'reason': refusal_reason(error)})
    if refused:
        incomplete.extend(refused)
        steps_refused = ', '.join(f'"{step["step"]}" ({step["reason"]})' for step in refused)
        raise IncompleteTemplate(
            f'The template "{created["title"]}" is in Tallyfy, but it is incomplete. Steps that Tallyfy refused: {steps_refused}')
    return created


def _step_body(step: Dict[str, Any]) -> Dict[str, Any]:
    """A step of a transformer, in the words of the API."""
    title = (step.get('name') or '').strip() or 'Untitled step'
    return {
        'title': title[:LONGEST_STEP_TITLE],
        'summary': step.get('description'),
        'step_type': step['type'] if step.get('type') in STEP_TYPES else 'task',
        'captures': normalize_captures([field for field in step.get('form_fields') or [] if field]),
    }
