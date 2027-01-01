"""
Whether a source client gives everybody, when the source answers page by page.

Somebody it leaves out is missing in the report of missing people too. Each source
below answers the way its API documentation says.
"""

import importlib.util
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PEOPLE = [{'id': str(number), 'email': f'person{number}@example.com'} for number in range(450)]
GROUPS = [{'id': f'g{number}', 'name': f'Group {number}'} for number in range(120)]


def page_of(rows, page, size):
    return rows[(page - 1) * size:page * size]


def monday(path, asked, body):
    query = body['query']
    name = re.search(r'(users|workspaces)', query).group(1)
    page = body['variables'].get('page', 1) if 'page: $page' in query else 1
    limit = re.search(r'limit: (\d+)', query)
    usual, most, rows = (200, 1000, PEOPLE) if name == 'users' else (25, 100, GROUPS)
    return {'data': {name: page_of(rows, page, min(int(limit.group(1)), most) if limit else usual)}}


def surveymonkey(path, asked, body):
    *_, members, number = path.split('/')
    if members == 'members':
        return PEOPLE[int(number)]
    names = [{'id': person['id'], 'username': f"Person {person['id']}"} for person in PEOPLE]
    rows = {'/v3/groups': GROUPS, '/v3/groups/g1/members': names}[path]
    page, size = int(asked.get('page', 1)), int(asked.get('per_page', 50))
    links = {'next': 'https://api.surveymonkey.com/v3/next'} if page * size < len(rows) else {}
    return {'data': page_of(rows, page, size), 'links': {'self': 'https://api.surveymonkey.com/v3', **links}}


def typeform(path, asked, body):
    if path == '/workspaces/g1':
        return {'id': 'g1', 'members': PEOPLE}
    assert path == '/workspaces'
    page, size = int(asked.get('page', 1)), min(int(asked.get('page_size', 10)), 50)
    return {'items': page_of(GROUPS, page, size), 'page_count': -(-len(GROUPS) // size), 'total_items': len(GROUPS)}


def client_of(vendor, class_name, source, monkeypatch):
    def send(adapter, request, **kwargs):
        url = urlsplit(request.url)
        asked = {name: values[0] for name, values in parse_qs(url.query).items()}
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(source(url.path, asked, json.loads(request.body or '{}'))).encode()
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', send)
    path = os.path.join(REPO_ROOT, vendor, 'src', 'api', f'{vendor}_client.py')
    spec = importlib.util.spec_from_file_location(f'{vendor}_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, class_name)('key')


def test_monday_gives_everybody(monkeypatch):
    client = client_of('monday', 'MondayClient', monday, monkeypatch)
    assert client.get_users() == PEOPLE
    assert client.get_workspaces() == GROUPS


def test_surveymonkey_gives_everybody(monkeypatch):
    waits = []
    monkeypatch.setattr(time, 'sleep', waits.append)
    client = client_of('surveymonkey', 'SurveyMonkeyClient', surveymonkey, monkeypatch)
    assert client.get_groups()['data'] == GROUPS
    assert client.get_group_members('g1')['data'] == PEOPLE
    assert sum(waits) >= len(PEOPLE) / 120 * 60  # It allows 120 requests a minute.


def test_typeform_gives_everybody(monkeypatch):
    client = client_of('typeform', 'TypeformClient', typeform, monkeypatch)
    assert client.get_workspaces()['items'] == GROUPS
    assert client.get_workspace_members('g1') == PEOPLE
