"""
The keys that somebody gives a migrator don't get into the output or into a file.

The text of a request that failed has its address in it, so a key must not be there.
"""

import importlib.util
import os
import runpy
import subprocess
import sys
import time

import pytest
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY = 'made-up-key'
# The migrators that take all their settings from the environment.
KEYS = {
    'basecamp': ['BASECAMP_ACCESS_TOKEN'], 'clickup': ['CLICKUP_API_KEY'], 'cognito-forms': ['COGNITO_FORMS_API_KEY'],
    'jotform': ['JOTFORM_API_KEY'], 'nextmatter': ['NEXTMATTER_API_KEY'], 'rocketlane': ['ROCKETLANE_API_KEY'],
    'surveymonkey': ['SURVEYMONKEY_ACCESS_TOKEN'], 'trello': ['TRELLO_API_KEY', 'TRELLO_TOKEN'],
    'typeform': ['TYPEFORM_API_KEY'], 'wrike': ['WRIKE_API_KEY'],
}
OTHER_SETTINGS = dict.fromkeys([
    'TALLYFY_ORGANIZATION', 'TALLYFY_ORG_ID', 'BASECAMP_ACCOUNT_ID', 'CLICKUP_WORKSPACE_ID', 'COGNITO_FORMS_ORGANIZATION',
], '0123456789abcdef0123456789abcdef')


@pytest.mark.parametrize('switches', [[], ['--dry-run']], ids=['run', 'dry run'])
@pytest.mark.parametrize('vendor', KEYS)
def test_a_refused_request_does_not_show_the_key(vendor, switches, tmp_path):
    run = subprocess.run(
        [sys.executable, __file__, vendor, *switches], cwd=tmp_path, capture_output=True, text=True, timeout=60,
        env={**os.environ, **OTHER_SETTINGS, **dict.fromkeys([*KEYS[vendor], 'TALLYFY_API_KEY'], KEY)})
    texts = {path.name: path.read_bytes().decode(errors='replace') for path in tmp_path.rglob('*') if path.is_file()}
    texts['output'] = run.stdout + run.stderr
    assert '401 Client Error' in texts['output'] and '401 Client Error' in texts['migration.log']
    assert [name for name, text in texts.items() if KEY in text] == []


@pytest.mark.parametrize('path, client, arguments, header, value', [
    ('jotform/src/api/jotform_client.py', 'JotformClient', [KEY], 'APIKEY', KEY),
    ('jotform/src/api/jotform_client_production.py', 'JotFormProductionClient', [], 'APIKEY', KEY),
    ('trello/src/api/trello_client.py', 'TrelloClient', [KEY, KEY], 'Authorization', f'OAuth oauth_consumer_key="{KEY}", oauth_token="{KEY}"'),
    ('trello/src/api/trello_client_production.py', 'TrelloProductionClient', [], 'Authorization', f'OAuth oauth_consumer_key="{KEY}", oauth_token="{KEY}"'),
])
def test_the_key_goes_out_in_a_header(path, client, arguments, header, value, monkeypatch):
    sent = []
    monkeypatch.setattr(requests.Session, 'send', lambda session, request, **kwargs: sent.append(request) or refuse(session, request))
    monkeypatch.setattr(time, 'sleep', lambda seconds: None)
    for name in ('JOTFORM_API_KEY', 'TRELLO_API_KEY', 'TRELLO_TOKEN'):
        monkeypatch.setenv(name, KEY)
    spec = importlib.util.spec_from_file_location('client_of_a_source', os.path.join(REPO_ROOT, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for params in ({'limit': 1}, None):
        with pytest.raises(Exception):
            getattr(module, client)(*arguments)._make_request('GET', '/forms', params=params)
    assert {request.headers[header] for request in sent} == {value}
    assert {request.url.split('/forms')[1] for request in sent} == {'?limit=1', ''}


def refuse(session, request, **kwargs):
    response = requests.Response()
    response.status_code, response.reason, response.url, response.request = 401, 'Unauthorized', request.url, request
    return response


if __name__ == '__main__':
    vendor = sys.argv.pop(1)
    requests.Session.send = refuse
    time.sleep = lambda seconds: None
    sys.path[:0] = [os.path.join(REPO_ROOT, vendor), REPO_ROOT]
    runpy.run_module('src.main', run_name='__main__')
