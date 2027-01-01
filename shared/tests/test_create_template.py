"""
Every client creates a template that Tallyfy takes, and reads its id.

The API here is a local server. As Tallyfy does, it refuses a template without a type or
a title, a step without a title, and a field with an id that it doesn't know. It answers
with what it made inside ``data``, and it makes no steps from the body of a template.
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_tallyfy_queries import OAUTH_VENDORS, ORG, REPORT_VENDORS, TOKEN_VENDORS, build_client
from shared.templates import IncompleteTemplate

TEMPLATES = f'/api/organizations/{ORG}/checklists'
PROCESSES = f'/api/organizations/{ORG}/runs'
TAKEN = 'taken'
TYPES = ['procedure', 'form', 'document']
STEP_TYPES = ['task', 'approval', 'expiring', 'email', 'expiring_email']
LONGEST_TITLE = 250
LONGEST_STEP_TITLE = 600
FIELD = {'id': 'cap0123456789abcdef0123456789abc', 'label': 'Your address', 'type': 'email'}


class Tallyfy(BaseHTTPRequestHandler):

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/oauth/token':
            return self._answer(200, {'access_token': 'token', 'expires_in': 3600})
        retry_after = self.server.too_many.pop(0) if self.server.too_many else TAKEN
        if retry_after != TAKEN:
            return self._answer(429, {'message': 'Too Many Attempts.'}, retry_after)
        self.server.requests.append((self.path, body))
        if body.get('title') == self.server.lost_step:
            return None  # The connection ends here, without an answer.
        if body.get('title') == self.server.broken_step:
            return self._answer(500, {'message': 'Server Error'})
        if self.path == PROCESSES:
            return self._answer(201, {'data': {'id': 'r1'}})
        if self.path == f'{TEMPLATES}/t1/steps':
            return self._create_step(body)
        if self.path == f'{TEMPLATES}/t1/steps/s1/captures' and 'id' not in body:
            return self._answer(201, {'data': {'id': 'f1', 'label': body['label']}})
        if self.path != TEMPLATES:
            return self._answer(404, {})
        errors = {}
        if body.get('type') not in TYPES:
            errors['type'] = ['The type field is required.']
        if not (body.get('title') or '').strip() or len(body['title']) > LONGEST_TITLE:
            errors['title'] = ['The title field is required.']
        if any('id' in field for field in body.get('prerun', [])):
            errors['prerun.0.id'] = ['The selected prerun.0.id is invalid.']
        if errors:
            return self._answer(422, {'message': 'The given data was invalid.', 'errors': errors})
        self._answer(201, {'data': {'id': 't1', 'title': body['title']}})

    def _create_step(self, body):
        errors = {}
        if body.get('checklist_id') != 't1':
            errors['checklist_id'] = ['The checklist id field is required.']
        if not body.get('title') or len(body['title']) > LONGEST_STEP_TITLE:
            errors['title'] = ['The title field is required.']
        if body.get('step_type', 'task') not in STEP_TYPES:
            errors['step_type'] = ['The selected step type is invalid.']
        if body.get('title') in self.server.refused_steps:
            errors['title'] = ['The title has a word that is not allowed.']
        if any('id' in field for field in body.get('captures', [])):
            errors['captures.0.id'] = ['The selected captures.0.id is invalid.']
        if errors:
            return self._answer(422, {'message': 'The given data was invalid.', 'errors': errors})
        self._answer(201, {'data': {'id': 's1', 'title': body['title']}})

    def _answer(self, status, body, retry_after=None):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(payload)))
        if retry_after:
            self.send_header('Retry-After', retry_after)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def tallyfy():
    server = HTTPServer(('127.0.0.1', 0), Tallyfy)
    server.requests, server.refused_steps = [], []
    # What the next requests get, TAKEN or a 429 with this Retry-After.
    server.too_many = []
    # The step that gets no answer, and the one that gets a 500.
    server.lost_step = server.broken_step = 'none'
    server.url = f'http://127.0.0.1:{server.server_port}'
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.fixture
def waits(monkeypatch):
    """How long a client waits each time, without waiting. The pauses between two requests aren't in it."""
    seconds = []
    monkeypatch.setattr(time, 'sleep', lambda wait: seconds.append(wait) if wait >= 1 else None)
    return seconds


def create(vendor, tallyfy, title, fields=(), steps=({'name': 'Read it'},)):
    client = build_client(vendor, tallyfy)
    if vendor in OAUTH_VENDORS:
        prerun = client.build_prerun_fields(list(fields))
        return client.create_checklist({'title': title, 'description': 'For new people', 'prerun': prerun})
    create_template = client.create_blueprint if vendor in TOKEN_VENDORS else client.create_checklist
    return create_template(title, 'For new people', prerun=list(fields), steps=list(steps))


@pytest.mark.parametrize('vendor', OAUTH_VENDORS + TOKEN_VENDORS + REPORT_VENDORS)
class TestCreateTemplate:

    def test_tallyfy_takes_it_and_the_client_reads_its_id(self, vendor, tallyfy):
        assert create(vendor, tallyfy, 'Onboarding')['id'] == 't1'
        _, sent = tallyfy.requests[0]
        assert (sent['title'], sent['type'], sent['summary']) == ('Onboarding', 'procedure', 'For new people')

    @pytest.mark.parametrize('name, title', [
        ('x' * 251, 'x' * 250), ('', 'Untitled'), ('  ', 'Untitled'), (None, 'Untitled'),
    ], ids=['long', 'empty', 'blank', 'none'])
    def test_it_always_has_a_title_that_fits(self, vendor, name, title, tallyfy):
        assert create(vendor, tallyfy, name)['title'] == title

    def test_its_kick_off_fields_go_with_it(self, vendor, tallyfy):
        create(vendor, tallyfy, 'Onboarding', [FIELD])
        _, sent = tallyfy.requests[0]
        assert [(field['label'], field['field_type']) for field in sent['prerun']] == [('Your address', 'email')]

    def test_it_is_sent_again_when_tallyfy_had_too_many_requests(self, vendor, tallyfy, waits):
        tallyfy.too_many = ['30']
        assert create(vendor, tallyfy, 'Onboarding')['id'] == 't1'
        assert waits == [30]


@pytest.mark.parametrize('vendor', TOKEN_VENDORS + REPORT_VENDORS)
def test_the_steps_go_to_the_new_template(vendor, tallyfy):
    create(vendor, tallyfy, 'Onboarding', steps=[{'name': 'Read it'}, {'name': 'Sign it'}])
    assert 'steps' not in tallyfy.requests[0][1]
    steps = [(path, step['title']) for path, step in tallyfy.requests[1:]]
    assert steps == [(f'{TEMPLATES}/t1/steps', 'Read it'), (f'{TEMPLATES}/t1/steps', 'Sign it')]


@pytest.mark.parametrize('vendor', TOKEN_VENDORS)
class TestStepsOfATemplate:

    def test_have_what_tallyfy_takes(self, vendor, tallyfy):
        choice = {'name': 'Ready', 'type': 'radio', 'options': [{'value': 'yes', 'label': 'Yes'}, {'value': 'no', 'label': 'No'}]}
        create(vendor, tallyfy, 'Onboarding', steps=[
            {'name': 'Sign it', 'type': 'approval', 'description': 'On paper', 'form_fields': [FIELD, None, choice]}])
        _, step = tallyfy.requests[1]
        assert (step['step_type'], step['summary']) == ('approval', 'On paper')
        assert [(field['label'], field['field_type'], field['required'], field['position']) for field in step['captures']] == [
            ('Your address', 'email', False, 1), ('Ready', 'radio', False, 2)]
        assert step['captures'][1]['options'] == [{'id': 1, 'text': 'Yes'}, {'id': 2, 'text': 'No'}]
        assert not any('id' in field for field in step['captures'])

    @pytest.mark.parametrize('step, title, step_type', [
        ({'name': 'x' * 601, 'type': 'email'}, 'x' * 600, 'email'), ({'name': ' ', 'type': 'text'}, 'Untitled step', 'task'),
        ({'name': None, 'type': None}, 'Untitled step', 'task'), ({}, 'Untitled step', 'task'),
    ], ids=['long', 'blank', 'none', 'nothing'])
    def test_have_a_title_and_a_type_that_fit(self, vendor, step, title, step_type, tallyfy):
        create(vendor, tallyfy, 'Onboarding', steps=[step])
        _, sent = tallyfy.requests[1]
        assert (sent['title'], sent['step_type']) == (title, step_type)

    def test_are_all_sent_and_the_refused_ones_are_told(self, vendor, tallyfy, waits):
        tallyfy.refused_steps = ['Read it', 'Burn it']
        client = build_client(vendor, tallyfy)
        with pytest.raises(IncompleteTemplate) as told:
            client.create_blueprint('Onboarding', steps=[{'name': name} for name in ('Read it', 'Sign it', 'Burn it')])
        assert [step['title'] for _, step in tallyfy.requests[1:]] == ['Read it', 'Sign it', 'Burn it']
        assert waits == []
        reason = 'The title has a word that is not allowed.'
        assert client.incomplete_templates == [
            {'template': 'Onboarding', 'step': 'Read it', 'reason': reason},
            {'template': 'Onboarding', 'step': 'Burn it', 'reason': reason}]
        assert str(told.value) == (
            'The template "Onboarding" is in Tallyfy, but it is incomplete. '
            f'Step "Read it": {reason} Step "Burn it": {reason}')

    def test_are_sent_again_when_tallyfy_had_too_many_requests(self, vendor, tallyfy, waits):
        client = build_client(vendor, tallyfy)
        tallyfy.too_many = [None, TAKEN, 'soon', '300']
        client.create_blueprint('Onboarding', steps=[{'name': 'Read it'}, {'name': 'Sign it'}])
        assert waits == [60, 60, 300]
        assert [body['title'] for _, body in tallyfy.requests] == ['Onboarding', 'Read it', 'Sign it']
        assert client.incomplete_templates == []

    def test_do_not_wait_for_ever(self, vendor, tallyfy, waits):
        client = build_client(vendor, tallyfy)
        tallyfy.too_many = [TAKEN, '10', '20', '30', '40', '50', '301']
        with pytest.raises(IncompleteTemplate):
            client.create_blueprint('Onboarding', steps=[{'name': 'Read it'}, {'name': 'Sign it'}])
        assert [body['title'] for _, body in tallyfy.requests] == ['Onboarding']
        assert waits == [10, 20, 30, 40]
        assert client.incomplete_templates == [
            {'template': 'Onboarding', 'step': step, 'reason': 'Too Many Attempts.'} for step in ('Read it', 'Sign it')]

    @pytest.mark.parametrize('fault, reason', [('lost_step', 'without response'), ('broken_step', 'Server Error')])
    def test_are_not_sent_again_after_another_fault(self, vendor, fault, reason, tallyfy, waits):
        """Tallyfy may have made the step all the same."""
        setattr(tallyfy, fault, 'Read it')
        client = build_client(vendor, tallyfy)
        with pytest.raises(IncompleteTemplate):
            client.create_blueprint('Onboarding', steps=[{'name': 'Read it'}, {'name': 'Sign it'}])
        assert [body['title'] for _, body in tallyfy.requests] == ['Onboarding', 'Read it', 'Sign it']
        (failed,) = client.incomplete_templates
        assert failed['step'] == 'Read it' and reason in failed['reason']
        assert waits == []

    def test_are_missing_when_the_source_gives_none(self, vendor, tallyfy):
        client = build_client(vendor, tallyfy)
        with pytest.raises(IncompleteTemplate) as told:
            client.create_blueprint('Onboarding')
        assert [body['title'] for _, body in tallyfy.requests] == ['Onboarding']
        reason = 'The source gave no steps for it.'
        assert client.incomplete_templates == [{'template': 'Onboarding', 'step': '', 'reason': reason}]
        assert str(told.value) == f'The template "Onboarding" is in Tallyfy, but it is incomplete. {reason}'

    def test_are_read_before_the_template_is_made(self, vendor, tallyfy):
        with pytest.raises(TypeError):
            create(vendor, tallyfy, 'Onboarding', steps=[{'name': 'Read it'}, {'name': 'Sign it', 'form_fields': ['a word']}])
        assert tallyfy.requests == []


@pytest.mark.parametrize('vendor', OAUTH_VENDORS)
def test_the_id_of_a_step_and_of_its_field_is_read(vendor, tallyfy):
    """The field needs the id of its step. Without it a template ends after the first step."""
    client = build_client(vendor, tallyfy)
    step = client.create_step('t1', {'title': 'Read it'})
    assert client.create_step_capture('t1', step['id'], FIELD)['id'] == 'f1'


@pytest.mark.parametrize('vendor', OAUTH_VENDORS + TOKEN_VENDORS)
def test_the_id_of_a_process_is_read(vendor, tallyfy):
    """Without it the process is in Tallyfy and the report calls it failed."""
    client = build_client(vendor, tallyfy)
    process = ({'checklist_id': 't1', 'title': 'Jane Doe'},) if vendor in OAUTH_VENDORS else ('t1', 'Jane Doe')
    assert client.create_process(*process)['id'] == 'r1'


@pytest.mark.parametrize('body, refused', [
    ({'title': 'Onboarding'}, ['type']), ({'type': 'procedure'}, ['title']), ({'name': 'Onboarding'}, ['type', 'title']),
    ({'title': 'Onboarding', 'type': 'task'}, ['type']), ({'title': 'x' * 251, 'type': 'procedure'}, ['title']),
    ({'title': 'Onboarding', 'type': 'procedure', 'prerun': [FIELD]}, ['prerun.0.id']),
])
def test_the_server_refuses_what_tallyfy_refuses(body, refused, tallyfy):
    answer = requests.post(tallyfy.url + TEMPLATES, json=body, timeout=10)
    assert (answer.status_code, list(answer.json()['errors'])) == (422, refused)


@pytest.mark.parametrize('body, refused', [
    ({'title': 'Read it'}, ['checklist_id']), ({'checklist_id': 't1', 'title': ''}, ['title']),
    ({'checklist_id': 't1', 'title': 'x' * 601}, ['title']), ({'checklist_id': 't1', 'title': 'Read it', 'step_type': 'text'}, ['step_type']),
    ({'checklist_id': 't1', 'title': 'Read it', 'captures': [FIELD]}, ['captures.0.id']),
])
def test_the_server_refuses_a_step_that_tallyfy_refuses(body, refused, tallyfy):
    answer = requests.post(f'{tallyfy.url}{TEMPLATES}/t1/steps', json=body, timeout=10)
    assert (answer.status_code, list(answer.json()['errors'])) == (422, refused)
