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
TEAMS = [{'id': 't1', 'name': 'Sales'}]
KINDS = ['admin', 'guest', 'view_only', 'member']
MONDAY_PEOPLE = [{**person, 'kind': KINDS[min(number, 3)], 'status': 'ACTIVE'} for number, person in enumerate(PEOPLE)]
SERVICE_USER = {'id': '900', 'email': 'service@example.com', 'kind': 'service_user', 'status': 'ACTIVE'}
BOARDS = [{'id': 'b1', 'name': 'Deals', 'items_page': {'items': [{'id': 'i1', 'name': 'A deal'}]}}]


# The fields that our queries read, as version 2026-10 of monday's API names them.
# A field with fields of its own has their type after the colon.
MONDAY = {
    'Query': 'complexity:Complexity users:User teams:Team workspaces:Workspace boards:Board',
    'Complexity': 'query reset_in_x_seconds',
    'User': 'id name email kind status title phone location created_at photo_url:PhotoUrl teams:Team',
    'PhotoUrl': 'thumb',
    'Team': 'id name picture_url users:User owners:User',
    'Workspace': 'id name kind description created_at settings:WorkspaceSettings',
    'WorkspaceSettings': 'icon:WorkspaceIcon',
    'WorkspaceIcon': 'color image',
    'Board': 'id name description board_kind state workspace_id permissions created_at updated_at tags:Tag groups:Group '
             'columns:Column views:BoardView owner:User items_page:ItemsResponse',
    'Tag': 'id name color',
    'Group': 'id title color position',
    'Column': 'id title type settings_str description',
    'BoardView': 'id name type settings_str',
    'ItemsResponse': 'cursor items:Item',
    'Item': 'id name state group:Group column_values:ColumnValue subitems:Item updates:Update assets:Asset created_at '
            'updated_at creator:User',
    'ColumnValue': 'id type text value',
    'Update': 'id body created_at creator:User',
    'Asset': 'id name url file_size uploaded_by:User',
}


def page_of(rows, page, size):
    return rows[(page - 1) * size:page * size]


def refused_fields(words, kind='Query'):
    """The fields between two braces that monday refuses: it has no such field, or the braces don't fit."""
    known = dict((field + ':').split(':')[:2] for field in MONDAY.get(kind, '').split())
    refused = []
    while (name := words.pop(0)) != '}':
        has_fields = words[0] == '{'
        if name not in known or has_fields != bool(known[name]):
            refused.append(f'{kind}.{name}')
        if has_fields:
            words.pop(0)
            refused += refused_fields(words, known.get(name))
    return refused


def monday(path, asked, body):
    query = body['query']
    words = re.findall(r'[{}]|\w+', re.sub(r'\(.*?\)', '', query, flags=re.DOTALL))
    refused = refused_fields(words[words.index('{') + 1:])
    kinds = re.search(r'user_kind: \{in: \[(.*?)\]\}', query)
    users = [
        {field: value for field, value in user.items() if field in words} for user in [SERVICE_USER, *MONDAY_PEOPLE]
        if not kinds or user['kind'].upper() in kinds.group(1).split(', ')
    ]
    if refused:
        return {'errors': [{'message': f'Refused: {refused}'}]}
    name = re.search(r'(users|workspaces|teams|boards)\b', query).group(1)
    page = body['variables'].get('page', 1) if 'page: $page' in query else 1
    limit = re.search(r'limit: (\d+)', query)
    usual, most, rows = {
        'users': (200, 1000, users), 'workspaces': (25, 100, GROUPS), 'teams': (200, 200, TEAMS), 'boards': (25, 100, BOARDS),
    }[name]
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
    assert [user['id'] for user in client.get_users()] == [person['id'] for person in PEOPLE]  # No service user.
    assert client.get_workspaces() == GROUPS


def test_monday_gives_the_kind_and_the_status_of_everybody(monkeypatch):
    client = client_of('monday', 'MondayClient', monday, monkeypatch)
    assert {(user['kind'], user['status']) for user in client.get_users()} == {(kind, 'ACTIVE') for kind in KINDS}


def test_monday_takes_every_query_of_a_migration(monkeypatch):
    client = client_of('monday', 'MondayClient', monday, monkeypatch)
    assert client.session.headers['API-Version'] == '2026-10'
    assert client.get_teams() == TEAMS
    assert list(client.get_boards('g1')) == BOARDS
    assert list(client.get_board_items('b1')) == BOARDS[0]['items_page']['items']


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
