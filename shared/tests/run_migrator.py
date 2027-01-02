"""
Runs one migrator from its command line, with a made-up source system.

    python3 run_migrator.py <migrator> <address of the local Tallyfy> [switches of the migrator]

Every request goes to the local address, whatever host the migrator names, so no
real account is ever touched. Files are written in the working directory.
SOURCE, as JSON, changes what the methods of the source client answer.
REFUSED names a method of the source client that gets a 401.
"""

import importlib
import inspect
import json
import os
import sys
import time
from datetime import datetime
from urllib.parse import urlsplit

import dotenv.main
import requests
import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ORG = '0123456789abcdef0123456789abcdef'

# Ada is already in Tallyfy. Bo and Cy are not. Dee has no address and no role. Eve has left.
# Each list holds the same five people, the way that source system answers.
ASANA_PEOPLE = [
    {'gid': '1', 'name': 'Ada Old', 'email': 'ada@example.com'},
    {'gid': '2', 'name': 'Bo New', 'email': 'bo@example.com'},
    {'gid': '3', 'name': 'Cy Guest', 'email': 'cy@example.com'},
    {'gid': '4', 'name': 'Dee Nomail', 'email': None},
]
KISSFLOW_PEOPLE = [
    {'Id': '1', 'FirstName': 'Ada', 'LastName': 'Old', 'Email': 'ada@example.com'},
    {'Id': '2', 'FirstName': 'Bo', 'LastName': 'New', 'Email': 'bo@example.com', 'Role': 'admin'},
    {'Id': '3', 'FirstName': 'Cy', 'LastName': 'Guest', 'Email': 'cy@example.com', 'Role': 'guest'},
    {'Id': '4', 'FirstName': 'Dee', 'LastName': 'Nomail', 'Email': None, 'Role': None},
    {'Id': '5', 'FirstName': 'Eve', 'LastName': 'Gone', 'Email': 'eve@example.com', 'Status': 'inactive'},
]
MONDAY_PEOPLE = [
    {'id': '1', 'name': 'Ada Old', 'email': 'ada@example.com', 'kind': 'member', 'status': 'ACTIVE'},
    {'id': '2', 'name': 'Bo New', 'email': 'bo@example.com', 'kind': 'admin', 'status': 'ACTIVE'},
    {'id': '3', 'name': 'Cy Guest', 'email': 'cy@example.com', 'kind': 'guest', 'status': 'ACTIVE'},
    {'id': '4', 'name': 'Dee Nomail', 'email': None, 'kind': None, 'status': 'ACTIVE'},
    {'id': '5', 'name': 'Eve Gone', 'email': 'eve@example.com', 'kind': 'member', 'status': 'INACTIVE'},
]
PIPEFY_PEOPLE = [
    {'id': '1', 'name': 'Ada Old', 'email': 'ada@example.com', 'role': 'member'},
    {'id': '2', 'name': 'Bo New', 'email': 'bo@example.com', 'role': 'admin'},
    {'id': '3', 'name': 'Cy Guest', 'email': 'cy@example.com', 'role': 'guest'},
    {'id': '4', 'name': 'Dee Nomail', 'email': None, 'role': None},
]
PROCESS_STREET_PEOPLE = [
    {'id': '1', 'firstName': 'Ada', 'lastName': 'Old', 'email': 'ada@example.com', 'role': 'Member'},
    {'id': '2', 'firstName': 'Bo', 'lastName': 'New', 'email': 'bo@example.com', 'role': 'Admin'},
    {'id': '3', 'firstName': 'Cy', 'lastName': 'Guest', 'email': 'cy@example.com', 'role': 'Anonymous Guest'},
    {'id': '4', 'firstName': 'Dee', 'lastName': 'Nomail', 'email': None, 'role': None},
    {'id': '5', 'firstName': 'Eve', 'lastName': 'Gone', 'email': 'eve@example.com', 'role': 'Member', 'active': False},
]
ROCKETLANE_PEOPLE = [
    {'id': '1', 'first_name': 'Ada', 'last_name': 'Old', 'email': 'ada@example.com'},
    {'id': '2', 'first_name': 'Bo', 'last_name': 'New', 'email': 'bo@example.com', 'role': 'admin'},
    {'id': '3', 'first_name': 'Cy', 'last_name': 'Guest', 'email': 'cy@example.com', 'role': 'guest'},
    {'id': '4', 'first_name': 'Dee', 'last_name': 'Nomail', 'email': None, 'role': None},
    {'id': '5', 'first_name': 'Eve', 'last_name': 'Gone', 'email': 'eve@example.com', 'active': False},
]
TYPEFORM_PEOPLE = [
    {'user_id': '1', 'name': 'Ada Old', 'email': 'ada@example.com', 'role': 'contributor'},
    {'user_id': '2', 'name': 'Bo New', 'email': 'bo@example.com', 'role': 'owner'},
    {'user_id': '3', 'name': 'Cy Guest', 'email': 'cy@example.com', 'role': 'viewer'},
    {'user_id': '4', 'name': 'Dee Nomail', 'email': None, 'role': None},
    {'user_id': '5', 'name': 'Eve Gone', 'email': 'eve@example.com', 'role': 'contributor', 'status': 'inactive'},
]
SURVEYMONKEY_PEOPLE = [
    {'username': 'Ada Old', 'email': 'ada@example.com', 'type': 'regular', 'status': 'active'},
    {'username': 'Cy Guest', 'email': 'cy@example.com', 'type': 'viewer', 'status': 'active'},
    {'username': 'Dee Nomail', 'email': None, 'type': None, 'status': 'active'},
    {'username': 'Eve Gone', 'email': 'eve@example.com', 'type': 'regular', 'status': 'pending'},
]

PEOPLE = {
    'asana': ASANA_PEOPLE, 'kissflow': KISSFLOW_PEOPLE, 'monday': MONDAY_PEOPLE, 'pipefy': PIPEFY_PEOPLE,
    'process-street': PROCESS_STREET_PEOPLE, 'rocketlane': ROCKETLANE_PEOPLE, 'surveymonkey': SURVEYMONKEY_PEOPLE,
    'typeform': TYPEFORM_PEOPLE,
}

# The addresses of the people who filled in the one form of the source. Without any there is no form.
RESPONDENTS = json.loads(os.getenv('RESPONDENTS', '[]'))
TYPEFORM_RESPONSES = {'items': [
    {'response_id': f'r{number}', 'answers': [
        {'type': 'email', 'email': email, 'field': {'id': 'q1', 'ref': 'q1', 'type': 'email'}},
        {'type': 'choices', 'choices': {'labels': ['Red', 'Blue']}, 'field': {'id': 'q2', 'type': 'multiple_choice'}},
    ]}
    for number, email in enumerate(RESPONDENTS)
], 'total_items': len(RESPONDENTS)}
SURVEYMONKEY_RESPONSES = {'data': [
    {'id': f'r{number}', 'metadata': {'respondent': {'email': email}},
     'pages': [{'id': 'p1', 'questions': [{'id': 'q1', 'answers': [{'text': email}]}]}]}
    for number, email in enumerate(RESPONDENTS)
], 'total': len(RESPONDENTS)}

MONDAY_BOARD = {
    'id': 'b1', 'name': 'Sales', 'description': None, 'board_kind': 'public', 'state': 'active', 'workspace_id': 'w1',
    'permissions': 'everyone', 'views': [],
    'groups': [{'id': 'g1', 'title': 'Open', 'position': '1'}],
    'tags': [{'name': 'urgent'}],
    'columns': [
        {'id': 'c1', 'title': 'Name', 'type': 'name', 'settings_str': '{}'},
        {'id': 'c2', 'title': 'Owner', 'type': 'people', 'settings_str': '{}'},
    ],
}
MONDAY_ITEM = {
    'id': 'i1', 'name': 'A deal', 'state': 'active', 'group': {'id': 'g1', 'title': 'Open'}, 'subitems': [], 'assets': [],
    'column_values': [{'id': 'c2', 'type': 'people', 'text': 'Ada Old', 'value': '{"personsAndTeams": [{"id": 1}]}'}],
    'updates': [{'id': 'n1', 'body': 'Called them', 'creator': {'id': '1', 'name': 'Ada Old'}}],
}


def surveymonkey(client, method, address, **kwargs):
    """Answers in place of SurveyMonkey. Only the address of one person gives email, type and status."""
    people = [{'id': str(number), 'group': 'g1', **person} for number, person in enumerate(SURVEYMONKEY_PEOPLE)]
    *_, group, members, number = ['', *address.split('/')]
    if members == 'members':
        person = next(person for person in people if (person['group'], person['id']) == (group, number))
        if person.get('refused'):
            raise requests.HTTPError('403 Client Error')
        return person
    if number == 'members':
        return {'data': [
            {'id': person['id'], 'username': person['username'], 'href': f"https://example.com/members/{person['id']}"}
            for person in people if person['group'] == members
        ]}
    answer = {
        '/users/me': {'username': json.loads(os.getenv('OWNER_USERNAME', '"work"')), 'email': 'bo@example.com', 'first_name': 'Bo', 'last_name': 'New'},
        '/groups': {'data': [{'id': 'g1', 'name': 'Team'}, {'id': 'g2', 'name': 'Other team'}]},
        '/surveys': {'data': [{'id': 's1', 'title': 'Contact'}] if RESPONDENTS else []},
        '/surveys/s1/details': {'id': 's1', 'title': 'Contact', 'pages': [{'id': 'p1', 'questions': [
            {'id': 'q1', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': 'Your address'}]},
        ]}]},
        '/surveys/s1/responses/bulk': SURVEYMONKEY_RESPONSES,
        **json.loads(os.getenv('SOURCE', '{}')),
    }[address]
    # A list has the pages
    return answer[kwargs['params']['page'] - 1] if isinstance(answer, list) else answer


# Stands for the real method of the client. It gets what it asks for from the methods beside it.
REAL = object()

# The source client each main.py uses, and what its methods answer, or a function that
# gives the answer. Every other method answers []. The client of SurveyMonkey is the real
# one, and a function answers its requests.
SOURCES = {
    'asana': ('AsanaClient', {
        'get_workspaces': [{'gid': 'w1', 'name': 'Work'}],
        'get_users': ASANA_PEOPLE,
        'get_projects': [{'gid': 'p1', 'name': 'Onboarding'}],
        'get_project_details': {'gid': 'p1', 'name': 'Onboarding', 'layout': 'list', 'team': {}},
        'get_tasks': [
            {'gid': 't1', 'name': 'Order a laptop', 'due_on': '2026-10-01', 'subtasks': [{'gid': '7', 'name': 'Ask IT'}]},
            {'gid': 't2', 'name': 'Meet the team', 'approval_status': 'pending'},
        ],
    }),
    'kissflow': ('KissflowClient', {
        'test_connection': {'Name': 'Work'},
        'get_users': KISSFLOW_PEOPLE,
        'get_datasets': [{'Id': 'd1', 'Name': 'Suppliers'}],
        'get_processes': [{'Id': 'p1', 'Name': 'Purchase'}],
        'get_process_fields': [{'Id': 'f1', 'Name': 'Amount', 'Type': 'number'}],
        'get_process_workflow': {'Steps': [
            {'Id': 's1', 'Name': 'Ask', 'Type': 'task', 'Fields': ['f1'], 'SLA': 24}, {'Id': 's2', 'Name': 'Agree', 'Type': 'approval'}]},
        'get_process_instances': [{'Id': 'i1', 'Type': 'process', 'ProcessId': 'p1'}],
        'get_boards': [{'Id': 'b1', 'Name': 'Sales'}],
        'get_board_items': [{'Id': 'i2', 'Type': 'board', 'BoardId': 'b1'}],
        'get_apps': [{'Id': 'a1', 'Name': 'Assets'}],
    }),
    'monday': ('MondayClient', {
        'get_workspaces': [{'id': 'w1', 'name': 'Work'}, {'id': 'w2', 'name': 'Empty'}],
        'get_boards': [MONDAY_BOARD],
        'get_board_items': [MONDAY_ITEM],
        'get_users': MONDAY_PEOPLE,
    }),
    'pipefy': ('PipefyClient', {
        'get_organization': {'name': 'Work'},
        'list_users': PIPEFY_PEOPLE,
    }),
    'process-street': ('ProcessStreetClient', {
        'discover_all_data': {'counts': {}, 'totals': {'total_objects': 0}},
        'list_users': PROCESS_STREET_PEOPLE,
        'get_workflow': REAL,
        'get_statistics': {'api_calls': 1, 'start_time': datetime(2026, 1, 1)},
    }),
    'rocketlane': ('RocketLaneClient', {
        'get_users': ROCKETLANE_PEOPLE,
        'get_customers': [{'name': 'A customer without an id'}],
        'get_project_templates': [{'id': 't1', 'name': 'Onboarding'}],
    }),
    'typeform': ('TypeformClient', {
        'get_workspaces': {'items': [{'id': 'w1', 'name': 'Work'}, {'id': 'w2', 'name': 'Sales'}]},
        # Ada is in both workspaces.
        'get_workspace_members': lambda workspace_id: TYPEFORM_PEOPLE[:1] if workspace_id == 'w1' else TYPEFORM_PEOPLE,
        'get_themes': {},
        'get_forms': {'items': [{'id': 'f1'}] if RESPONDENTS else []},
        'get_form': {'id': 'f1', 'title': 'Contact', 'fields': [
            {'id': 'q1', 'ref': 'q1', 'type': 'email', 'title': 'Your address'},
            {'id': 'q2', 'ref': 'q2', 'type': 'multiple_choice', 'title': 'Colours', 'properties': {
                'allow_multiple_selection': True, 'choices': [{'label': 'Red'}, {'label': 'Green'}, {'label': 'Blue'}],
            }},
        ]},
        'get_responses': TYPEFORM_RESPONSES,
    }),
    'surveymonkey': ('SurveyMonkeyClient', surveymonkey),
}


class Source:
    """Answers in place of a source client, and refuses each call that the real class would refuse."""
    stats = {}

    def __init__(self, client, answers):
        self._client = client
        self._answers = answers

    def __getattr__(self, method):
        signature = inspect.signature(getattr(self._client, method))

        def answer(*args, **kwargs):
            signature.bind(self, *args, **kwargs)
            if method == os.getenv('REFUSED'):
                raise requests.HTTPError('401 Client Error: Unauthorized')
            given = self._answers.get(method, [])
            if given is REAL:
                return getattr(self._client, method)(self, *args, **kwargs)
            return given(*args, **kwargs) if callable(given) else given
        return answer


def send_everything_to(address):
    send = requests.adapters.HTTPAdapter.send

    def send_here(self, request, **kwargs):
        parts = urlsplit(request.url)
        request.url = f'{address}{parts.path}'
        return send(self, request, **kwargs)

    requests.adapters.HTTPAdapter.send = send_here


def do_not_wait(seconds):
    """Stands in for time.sleep. A run that would stand still for hours fails."""
    assert seconds <= 300, f'This run would wait for {seconds} seconds.'


def configuration(vendor, address):
    """Settings and switches with which this migrator starts."""
    os.environ.update({
        'TALLYFY_API_URL': address, 'TALLYFY_API_KEY': 'key', 'TALLYFY_API_TOKEN': 'token',
        'TALLYFY_CLIENT_ID': 'id', 'TALLYFY_CLIENT_SECRET': 'secret', 'TALLYFY_ORG_SLUG': 'slug',
        'TALLYFY_ORG_ID': ORG, 'TALLYFY_ORGANIZATION': ORG,
        'ASANA_ACCESS_TOKEN': 'token', 'ASANA_WORKSPACE_GID': 'w1', 'TYPEFORM_API_KEY': 'key', 'SURVEYMONKEY_ACCESS_TOKEN': 'token',
        'PROCESS_STREET_API_KEY': 'key', 'ROCKETLANE_API_KEY': 'key',
    })
    if vendor == 'monday':
        return ['--api-token', 'token', '--tallyfy-key', 'key', '--tallyfy-org', ORG]
    if vendor == 'kissflow':
        source = dict.fromkeys(['subdomain', 'account_id', 'access_key_id', 'access_key_secret'], 'work')
        return ['--config', save({'kissflow': source, 'tallyfy': {'api_token': 'token', 'organization_id': ORG}})]
    if vendor in ('pipefy', 'process-street'):
        with open(os.path.join(REPO_ROOT, vendor, 'config', 'migration_config.yaml')) as file:
            config = yaml.safe_load(file)
        config['storage']['mapping_database']['path'] = 'mappings.db'
        config['storage']['checkpoints']['directory'] = 'checkpoints'
        # The settings of pipefy give these phases names that its main.py doesn't know.
        names = {'structure': 'pipes', 'data': 'cards'}
        config['migration']['phases'] = [names.get(phase, phase) for phase in config['migration']['phases']]
        return ['--config', save(config)]
    return []


def save(config):
    with open('config.json', 'w') as file:
        json.dump(config, file)
    return 'config.json'


def main():
    vendor, address, *switches = sys.argv[1:]
    sys.path[0] = os.path.join(REPO_ROOT, vendor)
    send_everything_to(address)
    time.sleep = do_not_wait
    # Only a .env of the test is read, and never the one of the person who runs the tests.
    dotenv.main.find_dotenv = lambda: os.path.abspath('.env')
    sys.argv = ['main.py', *configuration(vendor, address), *switches]
    migrator = importlib.import_module('src.main')
    if os.getenv('PEOPLE'):
        PEOPLE[vendor][:] = json.loads(os.environ['PEOPLE'])
    client_name, answers = SOURCES[vendor]
    client = getattr(migrator, client_name)
    if callable(answers):
        client._make_request = answers
    else:
        answers.update(json.loads(os.getenv('SOURCE', '{}')))
        setattr(migrator, client_name, lambda *args, **kwargs: Source(client, answers))
    if vendor in ('pipefy', 'process-street'):
        # Their run id is the time in seconds. With one id, --resume finds the run before it.
        orchestrator = getattr(migrator, 'PipefyMigrationOrchestrator', None) or migrator.MigrationOrchestrator
        orchestrator._generate_migration_id = lambda self: 'run'
    migrator.main()


if __name__ == '__main__':
    main()
