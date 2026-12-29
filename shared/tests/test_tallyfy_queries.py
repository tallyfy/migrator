"""
Members, templates and processes, read by every client from an API that answers
the way Tallyfy does.

The API here is a local server. A list route answers ``{"data", "meta"}`` with 10
rows, a query route answers at most 100 and says how to get the next page, and any
other path or organization is a 404.
"""

import glob
import importlib.util
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ORG = '0123456789abcdef0123456789abcdef'

OAUTH_VENDORS = ['bpmn', 'pipefy', 'process-street']
TOKEN_VENDORS = ['asana', 'kissflow', 'monday']
REPORT_VENDORS = ['basecamp', 'clickup', 'cognito-forms', 'google-forms', 'jotform', 'nextmatter',
                  'rocketlane', 'surveymonkey', 'trello', 'typeform', 'wrike']
MEMBER_VENDORS = OAUTH_VENDORS + TOKEN_VENDORS

LISTS = {
    'users': [{'id': str(i), 'name': f'Member {i}', 'email': f'member{i}@example.com'} for i in range(250)],
    'checklists': [{'id': f'c{i}', 'title': f'Template {i}'} for i in range(123)],
    'runs': [{'id': f'r{i}', 'name': f'Process {i}'} for i in range(145)],
}


class Handler(BaseHTTPRequestHandler):

    def do_GET(self):
        name = self._list_name('')
        self._answer(200, {'data': LISTS[name][:10], 'meta': {'pagination': {}}}) if name else self._answer(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/oauth/token':
            return self._answer(200, {'access_token': 'token', 'expires_in': 3600})
        name = self._list_name('/query')
        if not name:
            return self._answer(404, {})
        self.server.queries.append({'client': self.headers['X-Tallyfy-Client'], **body})
        if self.server.refusals:
            self.server.refusals -= 1
            return self._answer(429, {})

        rows = LISTS[name]
        if 'filter' in body:
            assert body['filter'].keys() == {'column', 'operator', 'value'} and body['filter']['operator'] == 'eq'
            wanted = body['filter']['value'].lower()
            rows = [r for r in rows if r[body['filter']['column']].lower() == wanted]
        assert 1 <= body['page_size'] <= 100
        start = int(body.get('cursor', 0))
        end = start + body['page_size']
        more = end < len(rows)
        self._answer(200, {
            'v': 1,
            'data': [{'id': r['id'], **{c: r[c] for c in body['columns']}} for r in rows[start:end]],
            'meta': {'hasMore': more, 'nextCursor': str(end) if more else None,
                     'count': len(rows) if body.get('count') == 'exact' else None},
        })

    def _list_name(self, suffix):
        match = re.fullmatch(f'/api/organizations/{ORG}/(users|checklists|runs){suffix}', self.path)
        return match and match.group(1)

    def _answer(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Retry-After', '0')
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def api():
    server = HTTPServer(('127.0.0.1', 0), Handler)
    server.queries, server.refusals = [], 0
    server.url = f'http://127.0.0.1:{server.server_port}'
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def load_client(vendor):
    path = os.path.join(REPO_ROOT, vendor, 'src', 'api', 'tallyfy_client.py')
    name = f'query_tallyfy_client_{vendor.replace("-", "_")}'
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.TallyfyClient


def build_client(vendor, api, organization=ORG):
    client_class = load_client(vendor)
    if vendor in OAUTH_VENDORS:
        client = client_class(api.url, 'id', 'secret', organization, 'slug')
    elif vendor in TOKEN_VENDORS:
        client = client_class('token', organization, f'{api.url}/api')
    else:
        client = client_class('key', organization, api.url)
    client.min_request_interval = 0
    return client


def find_member(client, email):
    find = getattr(client, 'find_user_by_email', None) or client.get_member_by_email
    return find(email)


def test_every_client_is_covered():
    clients = glob.glob(os.path.join(REPO_ROOT, '*', 'src', 'api', 'tallyfy_client.py'))
    vendors = sorted(os.path.relpath(p, REPO_ROOT).split(os.sep)[0] for p in clients)
    assert vendors == sorted(MEMBER_VENDORS + REPORT_VENDORS)


@pytest.mark.parametrize('vendor', MEMBER_VENDORS)
class TestMemberByEmail:

    def test_finds_a_member_whatever_the_case(self, vendor, api):
        member = find_member(build_client(vendor, api), 'Member249@Example.com')
        assert member == {'id': '249', 'name': 'Member 249', 'email': 'member249@example.com'}
        assert [q['client'] for q in api.queries] == ['APIClient']

    @pytest.mark.parametrize('email', ['nobody@example.com', '', None])
    def test_gives_none_when_nobody_has_the_address(self, vendor, email, api):
        assert find_member(build_client(vendor, api), email) is None

    def test_asks_again_when_the_api_is_busy(self, vendor, api):
        api.refusals = 1
        assert find_member(build_client(vendor, api), 'member7@example.com')['id'] == '7'
        assert len(api.queries) == 2


@pytest.mark.parametrize('vendor', OAUTH_VENDORS)
class TestWholeLists:

    def test_list_users_returns_every_member_once(self, vendor, api):
        assert build_client(vendor, api).list_users() == LISTS['users']
        assert len(api.queries) == 3

    def test_list_checklists_returns_every_template_once(self, vendor, api):
        assert build_client(vendor, api).list_checklists() == LISTS['checklists']


@pytest.mark.parametrize('vendor', REPORT_VENDORS)
class TestReport:

    def test_counts_every_template_and_process(self, vendor, api):
        assert build_client(vendor, api).get_statistics() == {'templates': 123, 'processes': 145}
        assert [q['client'] for q in api.queries] == ['APIClient', 'APIClient']

    @pytest.mark.parametrize('organization', [None, '', 'acme', ORG.upper(), f'{ORG}0'])
    def test_stops_without_an_organization_id(self, vendor, organization, api):
        """The message names the setting that this vendor's main.py reads."""
        main = open(os.path.join(REPO_ROOT, vendor, 'src', 'main.py')).read()
        setting, = set(re.findall(r"os\.getenv\('(TALLYFY_ORG\w*)'", main))
        with pytest.raises(ValueError, match=f'^{setting} must be the id'):
            build_client(vendor, api, organization)
