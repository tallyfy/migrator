"""
The keys that somebody gives a migrator don't get into the output or into a file.

The text of a request that failed has its address in it, so a key must not be there.
A key with a space or a line break at an end is refused before it is sent, and that text
has the key in it, so a migrator cleans its keys first.
"""

import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import time

import dotenv.main
import pytest
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO_ROOT)

from shared.keys import trim_keys  # noqa: E402

KEY = 'made-up-key'
TRELLO_TOKEN = 'another-made-up-key'
ORGANIZATION = '0123456789abcdef0123456789abcdef'
# The migrators that take all their settings from the environment.
KEYS = {
    'basecamp': ['BASECAMP_ACCESS_TOKEN'], 'clickup': ['CLICKUP_API_KEY'], 'cognito-forms': ['COGNITO_FORMS_API_KEY'],
    'jotform': ['JOTFORM_API_KEY'], 'nextmatter': ['NEXTMATTER_API_KEY'], 'rocketlane': ['ROCKETLANE_API_KEY'],
    'surveymonkey': ['SURVEYMONKEY_ACCESS_TOKEN'], 'trello': ['TRELLO_API_KEY', 'TRELLO_TOKEN'],
    'typeform': ['TYPEFORM_API_KEY'], 'wrike': ['WRIKE_API_KEY'],
}
OTHER_SETTINGS = dict.fromkeys([
    'TALLYFY_ORGANIZATION', 'TALLYFY_ORG_ID', 'BASECAMP_ACCOUNT_ID', 'CLICKUP_WORKSPACE_ID', 'COGNITO_FORMS_ORGANIZATION',
], ORGANIZATION)
OTHER_SETTINGS['TALLYFY_API_URL'] = 'https://api.tallyfy.com'
# These also need switches or a file with settings.
MORE_KEYS = {
    'asana': ['ASANA_ACCESS_TOKEN', 'TALLYFY_API_TOKEN'], 'kissflow': [], 'monday': [],
    'pipefy': ['PIPEFY_API_TOKEN', 'TALLYFY_CLIENT_ID', 'TALLYFY_CLIENT_SECRET'],
    'process-street': ['PROCESS_STREET_API_KEY', 'TALLYFY_CLIENT_ID', 'TALLYFY_CLIENT_SECRET'],
}


@pytest.mark.parametrize('switches', [[], ['--dry-run']], ids=['run', 'dry run'])
@pytest.mark.parametrize('vendor', KEYS)
def test_a_refused_request_does_not_show_the_key(vendor, switches, tmp_path):
    texts = texts_of_a_run(vendor, switches, dict.fromkeys([*KEYS[vendor], 'TALLYFY_API_KEY'], KEY), tmp_path)
    assert '401 Client Error' in texts['output'] and '401 Client Error' in texts['migration.log']
    assert [name for name, text in texts.items() if KEY in text] == []


@pytest.mark.parametrize('vendor', [*KEYS, *MORE_KEYS])
def test_a_key_is_cleaned_before_it_is_sent(vendor, tmp_path):
    key, folder = f' {KEY}\r\n', tmp_path / 'run'
    (tmp_path / 'settings.json').write_text(json.dumps(kissflow_settings(key)))
    switches = {
        'kissflow': ['--config', str(tmp_path / 'settings.json')],
        'monday': ['--api-token', key, '--tallyfy-key', key, '--tallyfy-org', ORGANIZATION],
    }.get(vendor, [])
    make_folder(vendor, folder)
    texts = texts_of_a_run(vendor, switches, dict.fromkeys([*{**KEYS, **MORE_KEYS}[vendor], 'TALLYFY_API_KEY'], key), folder)
    assert '401 Client Error' in texts['output']
    assert [name for name, text in texts.items() if KEY in text] == []


@pytest.mark.parametrize('vendor', [*KEYS, 'pipefy', 'process-street'])
def test_a_key_in_a_settings_file_is_cleaned_too(vendor, tmp_path):
    """The .env has to be read first, or its keys would stay as they are."""
    folder = tmp_path / 'run'
    make_folder(vendor, folder)
    (folder / '.env').write_text(''.join(
        f'{name}=" {KEY}\\r\\n"\n' for name in [*{**KEYS, **MORE_KEYS}[vendor], 'TALLYFY_API_KEY']))
    texts = texts_of_a_run(vendor, [], {}, folder)
    assert KEY in texts.pop('.env')
    assert '401 Client Error' in texts['output']
    assert [name for name, text in texts.items() if KEY in text] == []


@pytest.mark.parametrize('wrong', ['missing', None, 12345, ' \r\n'], ids=['missing', 'null', 'a number', 'empty'])
@pytest.mark.parametrize('section, name', [('kissflow', 'access_key_id'), ('kissflow', 'access_key_secret'), ('tallyfy', 'api_token')])
def test_kissflow_names_a_key_that_it_cannot_use(section, name, wrong, tmp_path):
    settings = kissflow_settings(KEY)
    settings[section][name] = wrong
    if wrong == 'missing':
        del settings[section][name]
    (tmp_path / 'settings.json').write_text(json.dumps(settings))
    output = texts_of_a_run('kissflow', ['--config', 'settings.json'], {}, tmp_path)['output']
    assert output == f'settings.json: "{name}" in "{section}" is missing, or it is not a text in quotes.\n'


def test_kissflow_names_a_key_when_its_section_is_missing(tmp_path):
    (tmp_path / 'settings.json').write_text('{}')
    output = texts_of_a_run('kissflow', ['--config', 'settings.json'], {}, tmp_path)['output']
    assert output == 'settings.json: "access_key_id" in "kissflow" is missing, or it is not a text in quotes.\n'


def test_a_key_that_is_typed_is_cleaned_too(tmp_path):
    key = f' {KEY}\r\n'
    texts = texts_of_a_run('asana', ['--asana-token', key, '--tallyfy-token', key], {}, tmp_path)
    assert '401 Client Error' in texts['output']
    assert [name for name, text in texts.items() if KEY in text] == []


@pytest.mark.parametrize('vendor, lines', [
    *((vendor, r'^ +load_dotenv\(\)\n +trim_keys\(\)$') for vendor in [*KEYS, 'bpmn', 'google-forms', 'pipefy', 'process-street']),
    ('asana', r"add_argument\('--tallyfy-token', type=str\.strip,"), ('monday', r"add_argument\('--tallyfy-key', type=str\.strip,"),
])
def test_each_migrator_cleans_its_keys(vendor, lines):
    """Some runs never get to a key. bpmn needs a file with a process, and google-forms a library
    that this test doesn't have. pipefy signs in to Tallyfy first, and asana and monday end when
    the source refuses its key. A setting of the environment wins over the .env, so there is no `override`."""
    with open(os.path.join(REPO_ROOT, vendor, 'src', 'main.py'), encoding='utf-8') as file:
        assert re.search(lines, file.read(), re.MULTILINE)


def test_only_keys_are_cleaned(monkeypatch):
    for name in ('MADE_UP_API_KEY', 'MADE_UP_TOKEN', 'MADE_UP_SECRET', 'MADE_UP_CLIENT_ID', 'MADE_UP_NAME'):
        monkeypatch.setenv(name, ' a b\r\n')
    trim_keys()
    assert {name: value for name, value in os.environ.items() if name.startswith('MADE_UP_')} == {
        'MADE_UP_API_KEY': 'a b', 'MADE_UP_TOKEN': 'a b', 'MADE_UP_SECRET': 'a b', 'MADE_UP_CLIENT_ID': 'a b',
        'MADE_UP_NAME': ' a b\r\n'}


@pytest.mark.parametrize('path, client, arguments, header, value', [
    ('jotform/src/api/jotform_client.py', 'JotformClient', [KEY], 'APIKEY', KEY),
    ('jotform/src/api/jotform_client_production.py', 'JotFormProductionClient', [], 'APIKEY', KEY),
    ('trello/src/api/trello_client.py', 'TrelloClient', [KEY, TRELLO_TOKEN], 'Authorization', f'OAuth oauth_consumer_key="{KEY}", oauth_token="{TRELLO_TOKEN}"'),
    ('trello/src/api/trello_client_production.py', 'TrelloProductionClient', [], 'Authorization', f'OAuth oauth_consumer_key="{KEY}", oauth_token="{TRELLO_TOKEN}"'),
])
def test_the_key_goes_out_in_a_header(path, client, arguments, header, value, monkeypatch):
    sent = []
    monkeypatch.setattr(requests.Session, 'send', lambda session, request, **kwargs: sent.append(request) or refuse(session, request))
    monkeypatch.setattr(time, 'sleep', lambda seconds: None)
    for name, key in (('JOTFORM_API_KEY', KEY), ('TRELLO_API_KEY', KEY), ('TRELLO_TOKEN', TRELLO_TOKEN)):
        monkeypatch.setenv(name, key)
    spec = importlib.util.spec_from_file_location('client_of_a_source', os.path.join(REPO_ROOT, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for params in ({'limit': 1}, None):
        with pytest.raises(Exception):
            getattr(module, client)(*arguments)._make_request('GET', '/forms', params=params)
    assert {request.headers[header] for request in sent} == {value}
    assert {request.url.split('/forms')[1] for request in sent} == {'?limit=1', ''}


def kissflow_settings(key):
    return {'kissflow': {'subdomain': 'example', 'account_id': '1', 'access_key_id': key, 'access_key_secret': key},
            'tallyfy': {'api_token': key, 'organization_id': ORGANIZATION}}


def make_folder(vendor, folder):
    """Make the folder for a run, with the config files that pipefy and process-street read there."""
    folder.mkdir()
    if vendor in ('pipefy', 'process-street'):
        shutil.copytree(os.path.join(REPO_ROOT, vendor, 'config'), folder / 'config')


def texts_of_a_run(vendor, switches, settings, folder):
    """Run a migrator while every request is refused. Return its output and each file of its folder."""
    run = subprocess.run(
        [sys.executable, __file__, vendor, *switches], cwd=folder, capture_output=True, text=True, timeout=60,
        env={**os.environ, **OTHER_SETTINGS, **settings})
    texts = {path.name: path.read_bytes().decode(errors='replace') for path in folder.rglob('*') if path.is_file()}
    return {**texts, 'output': run.stdout + run.stderr}


def refuse(session, request, **kwargs):
    response = requests.Response()
    response.status_code, response.reason, response.url, response.request = 401, 'Unauthorized', request.url, request
    return response


if __name__ == '__main__':
    vendor = sys.argv.pop(1)
    requests.Session.send = refuse
    time.sleep = lambda seconds: None
    # Only a .env of the test is read, and never the one of the person who runs the tests.
    dotenv.main.find_dotenv = lambda: os.path.abspath('.env')
    sys.path[:0] = [os.path.join(REPO_ROOT, vendor), REPO_ROOT]
    runpy.run_module('src.main', run_name='__main__')
