"""
What a migration does with people who are not in Tallyfy.

Each migrator runs from its command line, with a made-up source system and a
local Tallyfy that refuses what the real one refuses. It lists the missing people
in its report and sends nobody an email, unless --invite-missing-members is set.
"""

import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS))
sys.path[:0] = [TESTS, REPO_ROOT]
from run_migrator import ORG, SOURCES
from shared.missing_members import MissingMembers

MIGRATORS = sorted(SOURCES)
INSIDE = f'/api/organizations/{ORG}'
SWITCH = '--invite-missing-members'


class Tallyfy(BaseHTTPRequestHandler):
    """Members, guests, templates and processes of one organization."""

    def do_GET(self):
        self.server.requests.append(('GET', self.path, None))
        found = {INSIDE: {'name': 'Work'}, f'{INSIDE}/checklists/c1': self.server.template}.get(self.path)
        self._answer(200, {'data': found}) if found else self._answer(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append(('POST', self.path, body))
        actions = {
            '/oauth/token': lambda body: (200, {'access_token': 'token', 'expires_in': 3600}),
            f'{INSIDE}/users/query': self._members,
            f'{INSIDE}/users/invite': self._invite,
            f'{INSIDE}/guests': lambda body: (201, {'data': {'id': 1}}),
            f'{INSIDE}/checklists': self._create_template,
            f'{INSIDE}/runs': lambda body: self.server.refusal or (201, {'data': {'id': 'r1'}}),
            f'{INSIDE}/checklists/c1/steps': lambda body: (201, {'data': {'id': 's1'}}),
            f'{INSIDE}/checklists/query': self._nothing,
            f'{INSIDE}/runs/query': self._nothing,
        }
        self._answer(*actions.get(self.path, lambda body: (404, {}))(body))

    def _create_template(self, body):
        fields = [{**field, 'id': f'f{number}'} for number, field in enumerate(body['prerun'])]
        self.server.template = {'id': 'c1', 'title': body['title'], 'prerun': fields}
        return 201, {'data': self.server.template}

    def _nothing(self, body):
        return 200, {'data': [], 'meta': {'hasMore': False, 'count': 0}}

    def _members(self, body):
        members = self.server.members
        if 'filter' in body:
            wanted = body['filter']['value'].lower()
            members = [m for m in members if m['email'] == wanted]
        return 200, {'data': members, 'meta': {'hasMore': False, 'count': len(members)}}

    def _invite(self, body):
        if self.server.refusal:
            return self.server.refusal
        errors = {}
        for name in ('email', 'first_name', 'last_name', 'message'):
            if not body.get(name):
                errors[name] = [f'The {name.replace("_", " ")} field is required.']
        if body.get('role') not in ('admin', 'standard', 'light'):
            errors['role'] = ['The selected role is invalid.']
        if body['email'] in [m['email'] for m in self.server.members]:
            errors['email'] = ['This person is a member already.']
        if errors:
            return 422, {'error': True, 'message': 'The given data was invalid.', 'errors': errors}
        member = {'id': len(self.server.members) + 41, 'email': body['email']}
        self.server.members.append({**member, 'id': str(member['id'])})
        return 200, {'data': member}

    def _answer(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(payload)))
        if status == 429:
            self.send_header('Retry-After', '86000')
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def tallyfy():
    server = HTTPServer(('127.0.0.1', 0), Tallyfy)
    server.members = [{'id': '41', 'email': 'ada@example.com'}]
    server.requests, server.refusal, server.template = [], None, None
    server.url = f'http://127.0.0.1:{server.server_port}'
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def start(vendor, tallyfy, folder, *switches, **settings):
    """Runs the migrator in this folder, as somebody would from a terminal."""
    return subprocess.run(
        [sys.executable, os.path.join(TESTS, 'run_migrator.py'), vendor, tallyfy.url, *switches],
        cwd=folder, env={**os.environ, **settings}, capture_output=True, text=True, timeout=60,
    )


def newest_report(folder):
    reports = [path for path in folder.rglob('*') if re.search(r'migration_(report|final)|_summary', path.name)]
    text = max(reports, key=lambda path: path.stat().st_mtime).read_text()
    # One migrator writes its report as text, with the people in it as JSON.
    report, _ = json.JSONDecoder().raw_decode(text, text.index('{'))
    return report


def people_in_report(folder):
    """The missing and the invited people of the newest report, each as {name: person}."""
    report = newest_report(folder)
    return [{person['name']: person for person in report[key]} for key in ('missing_members', 'invited_members')]


def posted(tallyfy, path):
    return [body for method, where, body in tallyfy.requests if method == 'POST' and where == path]


def expected_role(vendor, name):
    """The role each made-up person has, by its name in Tallyfy."""
    if vendor == 'asana':  # the people Asana answers carry no role
        return 'standard'
    if name == 'Dee Nomail':  # no role at all, so each migrator's own default
        return 'light' if vendor in ('typeform', 'surveymonkey') else 'standard'
    return {'Bo New': 'admin', 'Cy Guest': 'light'}.get(name, 'standard')


def has_left(vendor):
    """The people who are in the source system but not active there."""
    return [] if vendor in ('asana', 'pipefy') else ['Eve Gone']


def test_every_migrator_that_looks_people_up_is_covered():
    mains = glob.glob(os.path.join(REPO_ROOT, '*', 'src', 'main.py'))
    found = [path.split(os.sep)[-3] for path in mains if 'missing_members(' in open(path).read()]
    assert sorted(found) == MIGRATORS


@pytest.mark.parametrize('path', sorted(glob.glob(os.path.join(REPO_ROOT, '*', 'src', 'api', 'tallyfy_client.py'))),
                         ids=lambda path: path.split(os.sep)[-4])
def test_no_client_can_create_a_member(path):
    client = open(path).read()
    assert not re.search(r'def \w*create_(user|member)', client)
    for address in ('/api/users', '{self.base_url}/members', "'/users'"):
        assert address not in client


@pytest.mark.parametrize('vendor', MIGRATORS)
class TestMissingPeople:

    def test_are_listed_and_get_no_email(self, vendor, tallyfy, tmp_path):
        run = start(vendor, tallyfy, tmp_path)
        assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]

        missing, invited = people_in_report(tmp_path)
        assert list(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert invited == {}
        assert missing['Bo New']['email'] == 'bo@example.com'
        assert missing['Dee Nomail']['email'] == ''
        for name, person in missing.items():
            assert person['role'] == expected_role(vendor, name)
        assert len(tallyfy.members) == 1

    def test_nothing_is_sent_but_lookups(self, vendor, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path)
        sent = {where for method, where, body in tallyfy.requests if method == 'POST'}
        assert f'{INSIDE}/users/query' in sent
        assert sent <= {f'{INSIDE}/{name}/query' for name in ('users', 'checklists', 'runs')} | {'/oauth/token'}

    def test_are_invited_once_when_the_switch_is_set(self, vendor, tallyfy, tmp_path):
        for folder in (tmp_path / 'first', tmp_path / 'second'):
            folder.mkdir()
            run = start(vendor, tallyfy, folder, SWITCH)
            assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
            missing, _ = people_in_report(folder)
            # Nobody is invited without an address, or after leaving.
            assert list(missing) == ['Dee Nomail'] + has_left(vendor)

        invitations = posted(tallyfy, f'{INSIDE}/users/invite')
        assert [(i['first_name'], i['last_name'], i['email'], i['role']) for i in invitations] == [
            ('Bo', 'New', 'bo@example.com', expected_role(vendor, 'Bo New')),
            ('Cy', 'Guest', 'cy@example.com', expected_role(vendor, 'Cy Guest')),
        ]
        assert [m['email'] for m in tallyfy.members] == ['ada@example.com', 'bo@example.com', 'cy@example.com']

    def test_a_dry_run_lists_them_and_invites_nobody(self, vendor, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path, SWITCH, '--dry-run')
        missing, invited = people_in_report(tmp_path)
        assert list(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert invited == {}
        assert posted(tallyfy, f'{INSIDE}/users/invite') == []

    @pytest.mark.parametrize('refusal', [
        (409, {'message': 'All seats are taken.'}),
        (429, {'message': 'You have reached the limit. Please try again later.'}),
    ], ids=['no seat', 'limit of the day'])
    def test_a_refused_invitation_is_told_and_stops_nothing(self, vendor, refusal, tallyfy, tmp_path):
        tallyfy.refusal = refusal
        run = start(vendor, tallyfy, tmp_path, SWITCH)
        assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
        missing, invited = people_in_report(tmp_path)
        assert list(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert refusal[1]['message'] in missing['Bo New']['note']
        assert invited == {}

    def test_the_help_says_that_each_person_gets_an_email(self, vendor, tallyfy, tmp_path):
        text = ' '.join(start(vendor, tallyfy, tmp_path, '--help').stdout.split())
        assert SWITCH in text and 'each of them gets an email' in text.lower()


def test_only_a_member_is_mapped(tallyfy, tmp_path):
    """The other migrators have this test in their own folder."""
    start('rocketlane', tallyfy, tmp_path)
    assert newest_report(tmp_path)['mappings'] == {'1': '41'}
    for vendor in ('typeform', 'surveymonkey'):
        start(vendor, tallyfy, tmp_path)
        assert newest_report(tmp_path)['validation']['users'] == {'expected': 1, 'validated': 1}


@pytest.mark.parametrize('vendor', [v for v in MIGRATORS if v not in ('typeform', 'surveymonkey')])
def test_a_run_for_the_report_only_invites_nobody(vendor, tallyfy, tmp_path):
    run = start(vendor, tallyfy, tmp_path, SWITCH, '--report-only')
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert posted(tallyfy, f'{INSIDE}/users/invite') == []


@pytest.mark.parametrize('vendor', ['asana', 'pipefy', 'process-street'])
def test_a_resumed_run_finds_somebody_who_was_invited_meanwhile(vendor, tallyfy, tmp_path):
    start(vendor, tallyfy, tmp_path)
    assert 'Bo New' in people_in_report(tmp_path)[0]

    tallyfy.members.append({'id': '42', 'email': 'bo@example.com'})
    if vendor == 'asana':  # It resumes only a run that was cut off.
        with sqlite3.connect(next(tmp_path.rglob('checkpoints.db'))) as database:
            database.execute("UPDATE migration_runs SET status = 'in_progress'")
    run = start(vendor, tallyfy, tmp_path, '--resume')
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    missing, _ = people_in_report(tmp_path)
    assert list(missing) == ['Cy Guest', 'Dee Nomail'] + has_left(vendor)


@pytest.mark.parametrize('vendor', ['typeform', 'surveymonkey'])
def test_somebody_who_filled_in_a_form_is_a_guest(vendor, tallyfy, tmp_path):
    start(vendor, tallyfy, tmp_path, SWITCH, RESPONSES='1')
    assert [guest['email'] for guest in posted(tallyfy, f'{INSIDE}/guests')] == ['zoe@example.com']
    assert 'zoe@example.com' not in [i['email'] for i in posted(tallyfy, f'{INSIDE}/users/invite')]


def test_typeform_goes_on_to_its_forms(tallyfy, tmp_path):
    run = start('typeform', tallyfy, tmp_path, RESPONSES='1')
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert newest_report(tmp_path)['errors'] == []
    assert [template['title'] for template in posted(tallyfy, f'{INSIDE}/checklists')] == ['Contact']
    assert [(process['checklist_id'], process['prerun']) for process in posted(tallyfy, f'{INSIDE}/runs')] == [
        ('c1', {'f0': 'zoe@example.com'}),
    ]


def test_typeform_reports_a_process_it_could_not_create(tallyfy, tmp_path):
    tallyfy.refusal = 422, {'message': 'The given data was invalid.'}
    start('typeform', tallyfy, tmp_path, RESPONSES='1')
    report = newest_report(tmp_path)
    assert report['statistics']['responses_migrated'] == 0
    assert len(report['errors']) == 1


def test_rocketlane_reports_how_many_items_failed(tallyfy, tmp_path):
    start('rocketlane', tallyfy, tmp_path)
    report = newest_report(tmp_path)
    assert report['phases']['users_customers']['customers']['failed'] == 1
    assert report['statistics']['errors'] == 1


class TestMissingMembers:
    """The helper itself, against the same local Tallyfy."""

    @pytest.fixture
    def send(self, tallyfy):
        def send(path, body):
            response = requests.post(f'{tallyfy.url}{INSIDE}{path}', json=body, timeout=5)
            response.raise_for_status()
            return response.json()
        return send

    @pytest.mark.parametrize('role, expected', [
        ('owner', 'admin'), ('Admin', 'admin'), ('member', 'standard'), ('standard', 'standard'),
        ('normal', 'standard'), ('light', 'light'), ('guest', 'light'),
    ])
    def test_gives_each_role_its_name_in_tallyfy(self, role, expected, send):
        people = MissingMembers(send)
        assert people.member_id('bo@example.com', 'Bo', 'New', role) is None
        assert people.missing == [{'name': 'Bo New', 'email': 'bo@example.com', 'role': expected, 'note': ''}]

    def test_gives_the_lowest_role_when_there_is_no_match_and_says_so(self, send):
        people = MissingMembers(send)
        people.member_id('bo@example.com', 'Bo', 'New', 'billing')
        assert people.missing[0]['role'] == 'light'
        assert "'billing'" in people.missing[0]['note']

    def test_lists_a_person_once(self, send):
        people = MissingMembers(send)
        for email in ('bo@example.com', 'Bo@example.com'):
            people.member_id(email, 'Bo', 'New', 'member')
        assert len(people.missing) == 1

    def test_says_what_the_invitation_lacks(self, send):
        people = MissingMembers(send, invite=True)
        people.member_id('bo@example.com', 'Bo', '', 'member')
        assert people.missing[0]['note'] == 'The invitation failed: The last name field is required.'

    def test_an_invitation_whose_answer_got_lost_still_counts(self, send, tallyfy):
        def send_and_lose_the_answer(path, body):
            answer = send(path, body)
            if path == '/users/invite':
                raise requests.ConnectionError('The connection broke.')
            return answer

        people = MissingMembers(send_and_lose_the_answer, invite=True)
        assert people.member_id('bo@example.com', 'Bo', 'New', 'member') == tallyfy.members[-1]['id']
        assert [person['name'] for person in people.invited] == ['Bo New']
        assert people.missing == []
