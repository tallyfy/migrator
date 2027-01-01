"""
Runs one migrator from its command line, with a made-up source system.

    python3 run_migrator.py <migrator> <address of the local Tallyfy> [switches of the migrator]

Every request goes to the local address, whatever host the migrator names, so no
real account is ever touched. Files are written in the working directory.
"""

import importlib
import json
import os
import sys
import time
from urllib.parse import urlsplit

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
    {'id': '1', 'name': 'Ada Old', 'email': 'ada@example.com'},
    {'id': '2', 'name': 'Bo New', 'email': 'bo@example.com', 'is_admin': True},
    {'id': '3', 'name': 'Cy Guest', 'email': 'cy@example.com', 'is_guest': True},
    {'id': '4', 'name': 'Dee Nomail', 'email': None},
    {'id': '5', 'name': 'Eve Gone', 'email': 'eve@example.com', 'enabled': False},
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
    {'id': '1', 'username': 'Ada Old', 'email': 'ada@example.com', 'type': 'full'},
    {'id': '3', 'username': 'Cy Guest', 'email': 'cy@example.com', 'type': 'viewer'},
    {'id': '4', 'username': 'Dee Nomail', 'email': None, 'type': None},
    {'id': '5', 'username': 'Eve Gone', 'email': 'eve@example.com', 'type': 'full', 'status': 'inactive'},
]

# Zoe only filled in a form. She is in no team. With RESPONSES=1 the source has her answer.
TYPEFORM_RESPONSES = {'items': [
    {'response_id': 'r1', 'answers': [
        {'type': 'email', 'email': 'zoe@example.com', 'field': {'id': 'q1', 'ref': 'q1', 'type': 'email'}},
    ]},
]}
SURVEYMONKEY_RESPONSES = {'data': [
    {'id': 'r1', 'metadata': {'respondent': {'email': 'zoe@example.com'}}},
]}

# The source client each main.py uses, and what its methods answer. Every other method answers [].
SOURCES = {
    'asana': ('AsanaClient', {
        'get_workspaces': [{'gid': 'w1', 'name': 'Work'}],
        'get_users': ASANA_PEOPLE,
    }),
    'kissflow': ('KissflowClient', {
        'test_connection': {'Name': 'Work'},
        'get_users': KISSFLOW_PEOPLE,
    }),
    'monday': ('MondayClient', {'get_users': MONDAY_PEOPLE}),
    'pipefy': ('PipefyClient', {
        'get_organization': {'name': 'Work'},
        'list_users': PIPEFY_PEOPLE,
    }),
    'process-street': ('ProcessStreetClient', {
        'discover_all_data': {'counts': {}, 'totals': {'total_objects': 0}},
        'list_users': PROCESS_STREET_PEOPLE,
    }),
    'rocketlane': ('RocketLaneClient', {
        'get_users': ROCKETLANE_PEOPLE,
        'get_customers': [{'name': 'A customer without an id'}],
    }),
    'typeform': ('TypeformClient', {
        'get_workspaces': {'items': [{'id': 'w1', 'name': 'Work'}]},
        'get_workspace_members': TYPEFORM_PEOPLE,
        'get_themes': {},
        'get_forms': {'items': [{'id': 'f1'}] if os.getenv('RESPONSES') else []},
        'get_form': {'id': 'f1', 'title': 'Contact', 'fields': [
            {'id': 'q1', 'ref': 'q1', 'type': 'email', 'title': 'Your address'},
        ]},
        'get_responses': TYPEFORM_RESPONSES,
    }),
    'surveymonkey': ('SurveyMonkeyClient', {
        'get_me': {'username': 'work', 'email': 'bo@example.com', 'first_name': 'Bo', 'last_name': 'New'},
        'get_groups': {'data': [{'id': 'g1'}]},
        'get_group_members': {'data': SURVEYMONKEY_PEOPLE},
        'get_surveys': {'data': [{'id': 's1'}] if os.getenv('RESPONSES') else []},
        'get_survey_details': {'id': 's1', 'title': 'Contact'},
        'get_survey_responses': SURVEYMONKEY_RESPONSES,
    }),
}


class Source:
    stats = {}

    def __init__(self, answers):
        self._answers = answers

    def __getattr__(self, method):
        return lambda *args, **kwargs: self._answers.get(method, [])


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
        config['migration']['options']['continue_on_error'] = False
        config['storage']['mapping_database']['path'] = 'mappings.db'
        config['storage']['checkpoints']['directory'] = 'checkpoints'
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
    sys.argv = ['main.py', *configuration(vendor, address), *switches]
    migrator = importlib.import_module('src.main')
    client_name, answers = SOURCES[vendor]
    setattr(migrator, client_name, lambda *args, **kwargs: Source(answers))
    if vendor in ('pipefy', 'process-street'):
        # Their run id is the time in seconds. With one id, --resume finds the run before it.
        orchestrator = getattr(migrator, 'PipefyMigrationOrchestrator', None) or migrator.MigrationOrchestrator
        orchestrator._generate_migration_id = lambda self: 'run'
    migrator.main()


if __name__ == '__main__':
    main()
