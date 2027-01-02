"""
What a migration does with people who are not in Tallyfy.

Each migrator runs from its command line, with a made-up source system and a
local Tallyfy that refuses what the real one refuses. It lists the missing people
in its report and sends nobody an email, unless --invite-missing-members is set.
"""

import glob
import importlib.util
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
from test_create_template import refused_answers, refused_fields, refused_step, refused_template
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
            f'{INSIDE}/runs': self._start_process,
            f'{INSIDE}/checklists/c1/steps': self._create_step,
            f'{INSIDE}/checklists/c1/steps/s1/captures': self._create_field,
            f'{INSIDE}/checklists/query': self._nothing,
            f'{INSIDE}/runs/query': self._nothing,
        }
        status, answer = actions.get(self.path, lambda body: (404, {}))(body)
        if status < 300:
            self.server.taken.append((self.path, body))
        self._answer(status, answer)

    def _create_template(self, body):
        errors = refused_template(body)
        if errors or self.server.refuses_templates:
            return 422, {'message': 'The given data was invalid.', 'errors': errors}
        # Tallyfy takes the spaces off both ends of each text that it gets
        fields = [{**field, 'id': f'f{number}', 'label': field['label'].strip()} for number, field in enumerate(body.get('prerun', []))]
        self.server.template = {'id': 'c1', 'title': body['title'], 'prerun': fields}
        return 201, {'data': self.server.template}

    def _create_step(self, body):
        errors = {'title': ['The title is not allowed.']} if self.server.refuses_steps else refused_step(body, 'c1')
        if errors:
            return 422, {'message': 'The given data was invalid.', 'errors': errors}
        return 201, {'data': {'id': 's1'}}

    def _start_process(self, body):
        errors = refused_answers((self.server.template or {}).get('prerun', []), body.get('prerun') or {})
        if errors:
            return 422, {'message': 'The given data was invalid.', 'errors': errors}
        return self.server.refusal or (201, {'data': {'id': 'r1'}})

    def _create_field(self, body):
        errors = refused_fields('capture', [body])
        if errors:
            return 422, {'message': 'The given data was invalid.', 'errors': errors}
        return 201, {'data': {'id': 'f1'}}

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
    server.requests, server.taken, server.refusal, server.template = [], [], None, None
    server.refuses_templates = server.refuses_steps = False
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


def newest_text(folder):
    reports = [path for path in folder.rglob('*') if re.search(r'migration_(report|final)|_summary', path.name)]
    return max(reports, key=lambda path: path.stat().st_mtime).read_text()


def newest_report(folder):
    # One migrator writes its report as text, with the people in it as JSON.
    text = newest_text(folder)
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
    if name == 'Bo New':  # an owner of one workspace in Typeform, and without a role in SurveyMonkey
        return 'standard' if vendor in ('asana', 'typeform', 'surveymonkey') else 'admin'
    return 'light' if name == 'Cy Guest' and vendor != 'asana' else 'standard'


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
        assert sorted(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert invited == {}
        assert missing['Bo New']['email'] == 'bo@example.com'
        assert missing['Dee Nomail']['email'] == ''
        for name, person in missing.items():
            assert person['role'] == expected_role(vendor, name)
        assert len(tallyfy.members) == 1

    def test_only_templates_and_their_processes_are_made(self, vendor, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path)
        sent = {where for method, where, body in tallyfy.requests if method == 'POST'}
        assert f'{INSIDE}/users/query' in sent
        assert sent <= {f'{INSIDE}/{name}/query' for name in ('users', 'checklists', 'runs')} | {
            '/oauth/token', f'{INSIDE}/checklists', f'{INSIDE}/checklists/c1/steps', f'{INSIDE}/runs'}

    def test_are_invited_once_when_the_switch_is_set(self, vendor, tallyfy, tmp_path):
        for folder in (tmp_path / 'first', tmp_path / 'second'):
            folder.mkdir()
            run = start(vendor, tallyfy, folder, SWITCH)
            assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
            missing, _ = people_in_report(folder)
            # Nobody is invited without an address, or after leaving.
            assert sorted(missing) == ['Dee Nomail'] + has_left(vendor)

        invitations = posted(tallyfy, f'{INSIDE}/users/invite')
        assert sorted((i['first_name'], i['last_name'], i['email'], i['role']) for i in invitations) == [
            ('Bo', 'New', 'bo@example.com', expected_role(vendor, 'Bo New')),
            ('Cy', 'Guest', 'cy@example.com', expected_role(vendor, 'Cy Guest')),
        ]
        assert sorted(m['email'] for m in tallyfy.members) == ['ada@example.com', 'bo@example.com', 'cy@example.com']

    @pytest.mark.parametrize('switches, settings', [(['--dry-run'], {}), ([], {'DRY_RUN': 'true'})],
                             ids=['switch', 'setting'])
    def test_a_dry_run_lists_them_and_makes_nothing(self, vendor, switches, settings, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path, SWITCH, *switches, **settings)
        missing, invited = people_in_report(tmp_path)
        assert 'this is a dry run' in missing['Bo New']['note']
        assert sorted(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert invited == {}
        assert {where for method, where, body in tallyfy.requests if method == 'POST'} <= {
            '/oauth/token', *(f'{INSIDE}/{name}/query' for name in ('users', 'checklists', 'runs'))}
        if vendor in ('pipefy', 'process-street', 'rocketlane'):  # Their sources have no template here.
            assert newest_report(tmp_path)['dry_run'] is True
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
        assert sorted(missing) == ['Bo New', 'Cy Guest', 'Dee Nomail'] + has_left(vendor)
        assert refusal[1]['message'] in missing['Bo New']['note']
        assert invited == {}

    def test_the_help_says_that_each_person_gets_an_email(self, vendor, tallyfy, tmp_path):
        text = ' '.join(start(vendor, tallyfy, tmp_path, '--help').stdout.split())
        assert SWITCH in text and 'each of them gets an email' in text.lower()


# What each source system says of a person, and the role that person may get in Tallyfy.
@pytest.mark.parametrize('vendor, people', [
    ('asana', [({}, 'member', 'standard')]),
    ('kissflow', [
        ({'Role': 'super_admin'}, 'super_admin', 'admin'),
        ({'Role': 'Admin'}, 'Admin', 'admin'),
        ({'Role': 'member', 'IsSuperAdmin': True}, 'super_admin', 'admin'),
        ({'Role': 'developer', 'IsDeveloper': True}, 'developer', 'standard'),
        ({'Role': 'process_admin', 'IsProcessAdmin': True}, 'process_admin', 'standard'),
        ({'Role': 'board_admin', 'IsBoardAdmin': True}, 'board_admin', 'standard'),
        ({'Role': 'member', 'Permissions': ['create_process', 'create_board', 'create_app']}, 'member', 'standard'),
        ({'Role': 'viewer', 'IsAppAdmin': True, 'Permissions': ['create_process']}, 'viewer', 'light'),
        ({'Role': 'light_user'}, 'light_user', 'light'),
    ]),
    ('monday', [
        ({'kind': 'admin'}, 'admin', 'admin'), ({'kind': 'member'}, 'member', 'standard'),
        ({'kind': 'view_only'}, 'view_only', 'light'), ({'kind': 'guest'}, 'guest', 'light'),
        ({'kind': 'portal_user'}, 'portal_user', 'light'),
    ]),
    ('pipefy', [
        ({'role': 'admin'}, 'admin', 'admin'), ({'role': 'normal'}, 'normal', 'standard'),
        ({'role': 'member'}, 'member', 'standard'), ({'role': 'guest'}, 'guest', 'light'),
    ]),
    ('process-street', [
        ({'role': 'Admin'}, 'Admin', 'admin'), ({'role': 'Manager'}, 'Manager', 'standard'),
        ({'role': 'Standard'}, 'Standard', 'standard'), ({'role': 'Guest'}, 'Guest', 'light'),
        ({'role': 'Anonymous Guest'}, 'Anonymous Guest', 'light'), ({'role': 'ReadOnly'}, 'ReadOnly', 'light'),
    ]),
    ('rocketlane', [
        ({'role': 'administrator'}, 'administrator', 'admin'), ({'role': 'manager'}, 'manager', 'standard'),
        ({'role': 'owner'}, 'owner', 'standard'), ({'role': 'team_lead'}, 'team_lead', 'standard'),
        ({'role': 'member', 'permissions': ['manage_projects', 'manage_users']}, 'member', 'standard'),
        ({'role': 'readonly', 'permissions': ['manage_billing']}, 'readonly', 'light'),
    ]),
    ('surveymonkey', [
        ({'type': 'account_owner'}, 'account_owner', 'admin'), ({'type': 'admin'}, 'admin', 'admin'),
        ({'type': 'regular'}, 'regular', 'standard'), ({'type': 'power'}, 'power', 'standard'),
        ({'type': 'full'}, 'full', 'standard'), ({'type': 'viewer'}, 'viewer', 'light'),
    ]),
    ('typeform', [
        ({'role': 'admin'}, 'workspace_admin', 'standard'), ({'role': 'owner'}, 'owner', 'standard'),
        ({'role': 'contributor'}, 'contributor', 'standard'), ({'role': 'viewer'}, 'viewer', 'light'),
    ]),
], ids=MIGRATORS)
def test_only_an_administrator_of_the_account_is_an_admin(vendor, people, tallyfy, tmp_path):
    source = [
        {**dict.fromkeys(('id', 'Id', 'gid', 'user_id'), str(number)), 'name': 'A person', 'username': 'A person',
         **dict.fromkeys(('email', 'Email'), f'{number}@example.com'), **person}
        for number, (person, _, _) in enumerate(people)
    ]
    start(vendor, tallyfy, tmp_path, PEOPLE=json.dumps(source))
    given = {person['email']: person for person in newest_report(tmp_path)['missing_members']}
    for number, (_, source_role, role) in enumerate(people):
        person = given[f'{number}@example.com']
        assert (person['source_role'], person['role']) == (source_role, role)


@pytest.mark.parametrize('vendor, name, role, higher', [
    ('typeform', 'name', 'role', 'owner'), ('surveymonkey', 'username', 'type', 'regular'),
])
def test_somebody_in_several_groups_is_invited_once_with_the_highest_role(
        vendor, name, role, higher, tallyfy, tmp_path):
    bo, cy, fay = [{'email': f'{first}@example.com', name: f'{first} New'} for first in ('bo', 'cy', 'fay')]
    people = [
        {**bo, role: 'viewer'}, {**bo, role: higher},
        {**cy, role: higher, 'status': 'inactive'}, {**cy, role: 'viewer'},  # Active in the second one only.
        fay, {**fay, role: 'viewer'},  # The first one gives no role.
    ]
    start(vendor, tallyfy, tmp_path, SWITCH, PEOPLE=json.dumps(people))
    assert {i['email']: i['role'] for i in posted(tallyfy, f'{INSIDE}/users/invite')} == {
        'bo@example.com': 'standard', 'cy@example.com': 'light', 'fay@example.com': 'light'}


@pytest.mark.parametrize('vendor, person_id, name', [('typeform', 'user_id', 'name'), ('surveymonkey', 'id', 'username')])
def test_somebody_without_an_address_is_compared_by_id(vendor, person_id, name, tallyfy, tmp_path):
    ada, dee = {person_id: '7', name: 'Ada Old'}, {person_id: '8', name: 'Dee Nomail'}
    people = [
        {**ada, 'group': 'g1', 'refused': True}, {**ada, 'group': 'g2', 'email': 'ada@example.com'},  # A member of Tallyfy.
        {**dee, 'group': 'g1', 'refused': True}, {**dee, 'group': 'g2', 'refused': True},
    ]
    start(vendor, tallyfy, tmp_path, PEOPLE=json.dumps(people))
    listed = [person['name'] for person in newest_report(tmp_path)['missing_members']]
    assert sorted(listed) == (['Bo New', 'Dee Nomail'] if vendor == 'surveymonkey' else ['Dee Nomail'])


def test_surveymonkey_lists_the_owner_of_the_token_once(tallyfy, tmp_path):
    people = [{'username': 'work', 'refused': True}, {'username': 'Dee Nomail', 'refused': True}]
    start('surveymonkey', tallyfy, tmp_path, PEOPLE=json.dumps(people))
    listed = [(person['name'], person['email']) for person in newest_report(tmp_path)['missing_members']]
    assert sorted(listed) == [('Bo New', 'bo@example.com'), ('Dee Nomail', '')]


@pytest.mark.parametrize('username', ['', None], ids=['empty', 'missing'])
def test_surveymonkey_compares_no_empty_usernames(username, tallyfy, tmp_path):
    people = json.dumps([{'username': username, 'refused': True}])
    start('surveymonkey', tallyfy, tmp_path, PEOPLE=people, OWNER_USERNAME=json.dumps(username))
    listed = [person['email'] for person in newest_report(tmp_path)['missing_members']]
    assert sorted(listed) == ['', 'bo@example.com']


def test_surveymonkey_lists_somebody_whose_details_it_refuses(tallyfy, tmp_path):
    people = [{'username': 'bo.new', 'email': 'bo@example.com', 'type': 'admin', 'refused': True},
              {'username': 'Cy New', 'email': 'cy@example.com', 'type': 'admin'}]
    run = start('surveymonkey', tallyfy, tmp_path, SWITCH, PEOPLE=json.dumps(people))
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    missing, invited = people_in_report(tmp_path)
    assert missing['bo.new'] == {
        'name': 'bo.new', 'email': '', 'source_role': '', 'role': 'standard',
        'note': 'The details of this person could not be read, so the address and the role are not known.'}
    assert invited['Cy New']['role'] == 'admin'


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
    assert sorted(missing) == ['Cy Guest', 'Dee Nomail'] + has_left(vendor)


# Zoe is in no team, she only filled in a form. Ada and Bo are in the team and filled it in too.
ANSWERS = json.dumps(['zoe@example.com', 'Ada@example.com', ' bo@example.com'])


@pytest.mark.parametrize('vendor', ['typeform', 'surveymonkey'])
class TestSomebodyWhoFilledInAForm:

    def test_is_a_guest_once_the_form_is_a_template(self, vendor, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path, SWITCH, RESPONDENTS=ANSWERS)
        assert [guest['email'] for guest in posted(tallyfy, f'{INSIDE}/guests')] == ['zoe@example.com']
        assert 'zoe@example.com' not in [i['email'] for i in posted(tallyfy, f'{INSIDE}/users/invite')]

    def test_is_no_guest_when_tallyfy_refused_the_template(self, vendor, tallyfy, tmp_path):
        tallyfy.refuses_templates = True
        start(vendor, tallyfy, tmp_path, RESPONDENTS=ANSWERS)
        assert len(posted(tallyfy, f'{INSIDE}/checklists')) == 1
        assert posted(tallyfy, f'{INSIDE}/guests') == []

    @pytest.mark.parametrize('switches, settings', [(['--dry-run'], {}), ([], {'DRY_RUN': 'Yes'})],
                             ids=['switch', 'setting'])
    def test_is_no_guest_in_a_dry_run(self, vendor, switches, settings, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path, SWITCH, *switches, RESPONDENTS=ANSWERS, **settings)
        statistics = newest_report(tmp_path)['statistics']
        assert (statistics['users_migrated'], statistics['responses_migrated']) == (1, 3)
        for path in ('checklists', 'guests', 'runs', 'users/invite'):
            assert posted(tallyfy, f'{INSIDE}/{path}') == []


def test_typeform_reports_a_template_that_tallyfy_refuses(tallyfy, tmp_path):
    tallyfy.refuses_templates = True
    start('typeform', tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]')
    report = newest_report(tmp_path)
    assert (report['status'], len(report['errors'])) == ('completed_with_errors', 1)
    assert posted(tallyfy, f'{INSIDE}/runs') == []


def test_typeform_makes_a_process_of_each_response(tallyfy, tmp_path):
    run = start('typeform', tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]')
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert newest_report(tmp_path)['errors'] == []
    assert [template['title'] for template in posted(tallyfy, f'{INSIDE}/checklists')] == ['Contact']
    assert [(process['checklist_id'], process['prerun']) for process in posted(tallyfy, f'{INSIDE}/runs')] == [
        ('c1', {'f0': 'zoe@example.com', 'f1': [
            {'id': 1, 'text': 'Red', 'selected': True}, {'id': 3, 'text': 'Blue', 'selected': True}]}),
    ]


@pytest.mark.parametrize('group_title, second, answered, prerun', [
    ('You', 'Kitchen', ['q1', 'q2'], {'f0': 'zoe@example.com', 'f1': 'Dirty'}),
    ('You', 'Kitchen', ['q2'], {'f1': 'Dirty'}),
    ('Kitchen', 'Kitchen', ['q1', 'q2'], {'f0': 'zoe@example.com', 'f1': 'Dirty'}),
    ('You', 'Your address', ['q1', 'q2'], None),
    ('You', 'Your address', ['q1'], None),
    ('You', 'Your address', ['q2'], None),
    ('You', 'Your address ', ['q1'], None),
    ('You', 'Your address ', ['q2'], None),
])
def test_typeform_reads_the_answers_inside_a_group_and_a_matrix(group_title, second, answered, prerun, tallyfy, tmp_path):
    """With the same title twice, an answer could end up in the field of the other question."""
    group = {'id': 'g1', 'type': 'group', 'title': group_title, 'properties': {'fields': [{'id': 'q1', 'type': 'email', 'title': 'Your address'}]}}
    matrix = {'id': 'm1', 'type': 'matrix', 'title': 'Rooms', 'properties': {'fields': [
        {'id': 'q2', 'type': 'multiple_choice', 'title': second, 'properties': {'choices': [{'label': 'Clean'}, {'label': 'Dirty'}]}}]}}
    answers = {'q1': {'type': 'email', 'email': 'zoe@example.com', 'field': {'id': 'q1'}}, 'q2': {'type': 'choice', 'choice': {'label': 'Dirty'}, 'field': {'id': 'q2'}}}
    start('typeform', tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]', SOURCE=json.dumps({
        'get_form': {'id': 'f1', 'title': 'Contact', 'fields': [group, matrix]}, 'get_responses': {'items': [{'response_id': 'r1', 'answers': [answers[question] for question in answered]}]}}))
    assert [process['prerun'] for process in posted(tallyfy, f'{INSIDE}/runs')] == ([prerun] if prerun else [])
    assert ['Your address' in error for error in newest_report(tmp_path)['errors']] == ([] if prerun else [True])


@pytest.mark.parametrize('vendor', ['typeform', 'surveymonkey'])
@pytest.mark.parametrize('refusal, processes, errors', [
    (None, 1, 0), ((422, {'message': 'The given data was invalid.'}), 0, 1),
], ids=['taken', 'refused'])
def test_a_process_is_counted_and_a_refused_one_is_an_error(vendor, refusal, processes, errors, tallyfy, tmp_path):
    tallyfy.refusal = refusal
    start(vendor, tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]')
    report = newest_report(tmp_path)
    assert len(posted(tallyfy, f'{INSIDE}/runs')) == 1
    assert (report['statistics']['responses_migrated'], len(report['errors'])) == (processes, errors)


def test_rocketlane_reports_how_many_items_failed(tallyfy, tmp_path):
    tallyfy.refuses_templates = True
    start('rocketlane', tallyfy, tmp_path)
    report = newest_report(tmp_path)
    assert report['phases']['users_customers']['customers']['failed'] == 1
    assert report['phases']['templates']['templates']['failed'] == 1
    assert report['statistics']['errors'] == 2


@pytest.mark.parametrize('choice, workspaces, boards', [
    ([], 2, 2), (['--workspace-ids', 'w2'], 1, 1), (['--board-ids', 'b1'], 2, 1), (['--board-ids', 'b9'], 2, 0),
])
def test_monday_finds_the_boards_that_were_asked_for(choice, workspaces, boards, tallyfy, tmp_path):
    start('monday', tallyfy, tmp_path, *choice)
    discovered = newest_report(tmp_path)['summary']['discovered']
    assert (discovered['workspaces'], discovered['boards']) == (workspaces, boards)


@pytest.mark.parametrize('vendor', ['rocketlane', 'surveymonkey', 'typeform'])
def test_a_client_reads_what_tallyfy_made(vendor, tallyfy):
    """Tallyfy answers with the new object inside `data`. The steps need the id of the template."""
    path = os.path.join(REPO_ROOT, vendor, 'src', 'api', 'tallyfy_client.py')
    spec = importlib.util.spec_from_file_location(f'{vendor}_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    client = module.TallyfyClient('key', ORG, tallyfy.url)

    assert client.create_checklist('Contact', steps=[{'name': 'Read it'}])['id'] == 'c1'
    assert [step['title'] for step in posted(tallyfy, f'{INSIDE}/checklists/c1/steps')] == ['Read it']
    assert client.create_run('c1', 'First')['id'] == 'r1'
    assert client.create_guest('zoe@example.com', 'Zoe')['id'] == 1


ROCKETLANE_PHASES = ['discovery', 'users_customers', 'templates', 'projects', 'validation']


@pytest.mark.parametrize('goes_on', ['false', 'true'])
@pytest.mark.parametrize('settings, stopped, without_it', [
    ({'REFUSED': 'get_customers'}, 'discovery', ['users_customers', 'templates', 'projects', 'validation']),
    ({'PEOPLE': '["nobody"]'}, 'users_customers', ['projects']),
    ({'TEMPLATE_BATCH_SIZE': 'none'}, 'templates', ['projects']),
    ({'PROJECT_BATCH_SIZE': 'none'}, 'projects', []),
])
def test_rocketlane_runs_only_the_phases_that_can_follow(settings, stopped, without_it, goes_on, tallyfy, tmp_path):
    run = start('rocketlane', tallyfy, tmp_path, SWITCH, CONTINUE_ON_ERROR=goes_on, **settings)
    assert run.returncode == 1
    phases = newest_report(tmp_path)['phases']
    assert [name for name in phases if 'error' in phases[name]] == [stopped]
    not_run = without_it if goes_on == 'true' else ROCKETLANE_PHASES[ROCKETLANE_PHASES.index(stopped) + 1:]
    assert {name: phases[name] for name in phases if 'not_run' in phases[name]} == {
        name: {'not_run': f'{stopped} failed'} for name in not_run}
    assert list(phases) == ROCKETLANE_PHASES
    for name in not_run:
        assert f'Phase {name} not run: {stopped} failed' in run.stdout
    assert 'Migration completed' not in run.stdout
    if stopped == 'discovery':
        assert all(where.endswith('/query') for method, where, body in tallyfy.requests if method == 'POST')


@pytest.mark.parametrize('goes_on', ['false', 'true'])
def test_rocketlane_ends_well_when_no_phase_stops(goes_on, tallyfy, tmp_path):
    run = start('rocketlane', tallyfy, tmp_path, CONTINUE_ON_ERROR=goes_on)
    assert run.returncode == 0
    phases = newest_report(tmp_path)['phases']
    assert list(phases) == ROCKETLANE_PHASES
    assert not any('error' in phase or 'not_run' in phase for phase in phases.values())
    assert 'Migration completed' in run.stdout


@pytest.mark.parametrize('refused, code', [('none', 0), ('list_users', 1)])
def test_process_street_ends_with_an_error_when_a_phase_stopped(refused, code, tallyfy, tmp_path):
    run = start('process-street', tallyfy, tmp_path, REFUSED=refused)
    assert run.returncode == code
    phases = newest_report(tmp_path)['results']
    assert [name for name in phases if phases[name].get('status') == 'failed'] == ['users'] * code
    assert list(phases)[-1] == 'validation'
    assert ('Migration completed' in run.stdout + run.stderr) == (code == 0)


@pytest.mark.parametrize('goes_on', ['false', 'true'])
def test_rocketlane_reports_a_phase_that_stopped_and_who_was_invited(goes_on, tallyfy, tmp_path):
    run = start('rocketlane', tallyfy, tmp_path, SWITCH, TEMPLATE_BATCH_SIZE='none', CONTINUE_ON_ERROR=goes_on)
    assert run.returncode == 1
    report = newest_report(tmp_path)
    assert 'none' in report['phases']['templates']['error']
    assert report['statistics']['errors'] == 2  # The phase, and the customer without an id.
    assert [person['name'] for person in report['invited_members']] == ['Bo New', 'Cy Guest']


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
        ('Super Admin', 'admin'), ('Admin', 'admin'), ('owner', 'standard'), ('member', 'standard'),
        ('normal', 'standard'), ('light', 'light'), ('guest', 'light'), ('view_only', 'light'),
    ])
    def test_gives_each_role_its_name_in_tallyfy(self, role, expected, send):
        people = MissingMembers(send)
        assert people.member_id('bo@example.com', 'Bo', 'New', role) is None
        assert people.missing == [
            {'name': 'Bo New', 'email': 'bo@example.com', 'source_role': role, 'role': expected, 'note': ''}]

    def test_gives_the_lowest_role_when_there_is_no_match_and_says_so(self, send):
        people = MissingMembers(send)
        people.member_id('bo@example.com', 'Bo', 'New', 'billing')
        assert (people.missing[0]['source_role'], people.missing[0]['role']) == ('billing', 'light')
        assert 'no such role' in people.missing[0]['note']

    def test_lists_a_person_once(self, send):
        people = MissingMembers(send)
        for email in (' bo@example.com', 'Bo@example.com', 'bo@example.com '):
            people.member_id(email, 'Bo', 'New', 'member')
        assert [person['email'] for person in people.missing] == ['bo@example.com']

    def test_finds_a_member_whose_address_has_a_space(self, send):
        people = MissingMembers(send)
        assert people.member_id('ada@example.com ', 'Ada', 'Old', 'member') == '41'
        assert people.missing == []

    def test_says_what_the_invitation_lacks(self, send):
        people = MissingMembers(send, invite=True)
        people.member_id('bo@example.com', 'Bo', '', 'member')
        assert people.missing[0]['note'] == 'The invitation failed: The last name field is required.'

    @pytest.mark.parametrize('setting, invited', [
        ('true', 0), ('True', 0), ('TRUE', 0), ('1', 0), ('yes', 0), (' true ', 0),
        ('', 1), ('false', 1), ('0', 1), ('no', 1),
    ])
    def test_invites_nobody_when_dry_run_is_set(self, setting, invited, send, tallyfy, monkeypatch):
        monkeypatch.setenv('DRY_RUN', setting)
        MissingMembers(send, invite=True).member_id('bo@example.com', 'Bo', 'New', 'member')
        assert len(posted(tallyfy, f'{INSIDE}/users/invite')) == invited

    def test_names_who_was_invited_in_the_log(self, send, caplog):
        caplog.set_level('INFO')
        MissingMembers(send, invite=True).member_id('bo@example.com', 'Bo', 'New', 'member')
        assert 'Invited to Tallyfy: Bo New, bo@example.com, standard.' in caplog.messages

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
