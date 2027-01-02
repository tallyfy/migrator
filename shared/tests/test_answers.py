"""
Where each answer of the source goes.

Each value is in the process, or the report names it with its response or its card. Each
migrator runs from its command line, as in test_missing_members.py, with answers in the
shape that its source system gives.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_missing_members import INSIDE, newest_report, posted, start, tallyfy  # noqa: F401


def started(tallyfy):
    """The kick-off answers of each process that has started."""
    return [body.get('prerun') for path, body in tallyfy.taken if path == f'{INSIDE}/runs']


def typeform(tallyfy, folder, fields, answers, **more):
    """Runs typeform with one response. The answers stand beside the fields, or are None."""
    return start('typeform', tallyfy, folder, RESPONDENTS='["zoe@example.com"]', SOURCE=json.dumps({
        'get_form': {'id': 'f1', 'title': 'Contact', 'fields': fields},
        'get_responses': {'total_items': 1, 'items': [{'response_id': 'r1', 'answers': answers}], **more},
    }))


@pytest.mark.parametrize('group, question, answered, prerun', [
    ('You', 'Kitchen', ['q1', 'q2'], {'f0': 'zoe@example.com', 'f1': 'Dirty'}),
    ('You', 'Kitchen ', ['q2'], {'f1': 'Dirty'}),
    ('Kitchen', 'Kitchen', ['q1', 'q2'], {'f0': 'zoe@example.com', 'f1': 'Dirty'}),
    ('You', 'Your address', ['q1', 'q2'], None),
    ('You', 'Your address', ['q1'], None),
    ('You', 'Your address', ['q2'], None),
    ('You', 'Your address ', ['q2'], None),
])
def test_typeform_with_a_group_and_a_matrix(group, question, answered, prerun, tallyfy, tmp_path):
    """With two questions of one title, nobody can tell which one an answer belongs to."""
    answers = {
        'q1': {'type': 'email', 'email': 'zoe@example.com', 'field': {'id': 'q1', 'type': 'email'}},
        'q2': {'type': 'choice', 'choice': {'label': 'Dirty'}, 'field': {'id': 'q2', 'type': 'multiple_choice'}},
    }
    typeform(tallyfy, tmp_path, [
        {'id': 'g1', 'type': 'group', 'title': group, 'properties': {'fields': [{'id': 'q1', 'type': 'email', 'title': 'Your address'}]}},
        {'id': 'm1', 'type': 'matrix', 'title': 'Rooms', 'properties': {'fields': [
            {'id': 'q2', 'type': 'multiple_choice', 'title': question, 'properties': {'choices': [{'label': 'Clean'}, {'label': 'Dirty'}]}}]}},
    ], [answers[number] for number in answered])
    assert started(tallyfy) == ([prerun] if prerun else [])
    assert ['"Your address"' in error for error in newest_report(tmp_path)['errors']] == ([] if prerun else [True])


def pipefy(tallyfy, folder, start_form, phase, answers):
    """Runs pipefy with one card. The answers are the value or the values of each field."""
    pipe = {'id': 'p1', 'name': 'Sales', 'start_form_fields': start_form, 'phases': [{'id': 'h1', 'name': 'Open', 'fields': phase}]}
    fields = [{'field': field, **answers[field['id']]} for field in [*start_form, *phase] if field['id'] in answers]
    card = {'id': 'k1', 'title': 'A deal', 'fields': fields}
    start('pipefy', tallyfy, folder, SOURCE=json.dumps({'list_pipes': [pipe], 'get_pipe': pipe, 'list_cards': [card]}))
    return newest_report(folder)['results']['cards']


@pytest.mark.parametrize('start_form, phase, answered, prerun, step_values', [
    (['Name', 'Town'], [], ['s0', 's1'], {'f0': 'answer to s0', 'f1': 'answer to s1'}, None),
    (['Notes'], ['Notes'], ['s0', 'p0'], {'f0': 'answer to s0'}, {'s0': 'answer to p0'}),
    (['Notes'], ['Notes'], ['s0'], {'f0': 'answer to s0'}, None),
    (['Notes'], ['Notes'], ['p0'], None, {'s0': 'answer to p0'}),
    (['Name'], ['Notes', 'Notes'], ['p0', 'p1'], None, {'s0': 'answer to p0', 's1': 'answer to p1'}),
    (['Notes', 'Notes'], [], ['s0', 's1'], 'refused', None),
    (['Notes', 'Notes'], [], ['s1'], 'refused', None),
])
def test_pipefy_with_equal_labels(start_form, phase, answered, prerun, step_values, tallyfy, tmp_path):
    """Each value stays in its own part of the card. Two equal labels in the start form can't be told apart."""
    start_form = [{'id': f's{number}', 'label': label, 'type': 'short_text'} for number, label in enumerate(start_form)]
    phase = [{'id': f'p{number}', 'label': label, 'type': 'short_text'} for number, label in enumerate(phase)]
    cards = pipefy(tallyfy, tmp_path, start_form, phase, {name: {'value': f'answer to {name}'} for name in answered})
    refused = prerun == 'refused'
    assert started(tallyfy) == ([] if refused else [prerun])
    assert [body['taskdata'] for method, _, body in tallyfy.requests if method == 'PUT'] == ([step_values] if step_values else [])
    assert (cards['successful'], cards['failed']) == ((0, 1) if refused else (1, 0))
    assert ['"Notes"' in error for error in cards['errors']] == ([True] if refused else [])
    assert [process['name'] for process in posted(tallyfy, f'{INSIDE}/runs')] == ([] if refused else ['A deal'])


@pytest.mark.parametrize('in_start_form', [True, False])
def test_pipefy_with_a_choice_that_is_gone(in_start_form, tallyfy, tmp_path):
    """Somebody can take a choice out of a pipe after it was picked. The card isn't complete without it."""
    field = {'id': 'rooms', 'label': 'Rooms', 'type': 'checklist_vertical', 'options': ['Kitchen', 'Bath']}
    cards = pipefy(tallyfy, tmp_path, *([field], []) if in_start_form else ([], [field]),
                   {'rooms': {'value': '["Kitchen", "Cellar"]', 'array_value': ['Kitchen', 'Cellar']}})
    assert (cards['successful'], cards['failed']) == (0, 1)
    assert ['Rooms: Cellar' in error for error in cards['errors']] == [True]


PICKED = {'Clean': {'id': 1, 'text': 'Clean', 'selected': True}}
DUSTY = 'Response r1: Tallyfy has no place for this answer. Kitchen: Dusty'
PLAN = 'https://api.typeform.com/forms/f1/responses/r1/fields/q1/files/plan.pdf'


@pytest.mark.parametrize('kind, several, answer, value, error', [
    ('multiple_choice', False, {'type': 'choice', 'choice': {'id': 'c2', 'ref': 'x', 'label': 'Dirty'}}, 'Dirty', None),
    ('multiple_choice', False, {'type': 'choice', 'choice': {'other': 'Dusty'}}, None, DUSTY),
    ('multiple_choice', False, {'type': 'choice', 'choice': {'id': 'c3', 'label': 'Gone'}}, 'no process', 'Kitchen: Gone'),
    ('dropdown', False, {'type': 'choice', 'choice': {'id': 'c3', 'label': 'Gone'}}, 'no process', 'Kitchen: Gone'),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'labels': ['Clean'], 'other': 'Dusty'}}, [PICKED['Clean']], DUSTY),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'other': 'Dusty'}}, None, DUSTY),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'labels': ['Clean', 'Gone']}}, 'no process', 'Kitchen: Gone'),
    ('yes_no', False, {'type': 'boolean', 'boolean': True}, 'Yes', None),
    ('yes_no', False, {'type': 'boolean', 'boolean': False}, 'No', None),
    ('legal', False, {'type': 'boolean', 'boolean': True}, 'I Accept', None),
    ('legal', False, {'type': 'boolean', 'boolean': False}, 'I Decline', None),
    ('file_upload', False, {'type': 'file_url', 'file_url': PLAN},
     [{'filename': 'plan.pdf', 'source': 'url', 'subject': {}, 'uploaded_from': '', 'url': PLAN}], None),
])
def test_typeform_with_each_kind_of_answer(kind, several, answer, value, error, tallyfy, tmp_path):
    properties = {'allow_multiple_selection': several, 'allow_other_choice': True, 'choices': [{'label': 'Clean'}, {'label': 'Dirty'}]}
    question = {'id': 'q1', 'type': kind, 'title': 'Kitchen', 'properties': properties if kind in ('multiple_choice', 'dropdown') else {}}
    run = typeform(tallyfy, tmp_path, [question], [{**answer, 'field': {'id': 'q1', 'type': kind, 'ref': 'x'}}])
    assert started(tallyfy) == ([] if value == 'no process' else [{'f0': value} if value else None])
    errors = newest_report(tmp_path)['errors']
    assert [error in given and given.startswith('Response r1: ') for given in errors] == ([True] if error else [])
    assert run.returncode == (1 if error else 0)


def test_typeform_says_how_many_responses_it_leaves(tallyfy, tmp_path):
    answer = {'type': 'text', 'text': 'Zoe', 'field': {'id': 'q1', 'type': 'short_text'}}
    run = typeform(tallyfy, tmp_path, [{'id': 'q1', 'type': 'short_text', 'title': 'Name'}], [answer], total_items=300)
    report = newest_report(tmp_path)
    assert (report['statistics']['responses_migrated'], report['statistics']['responses_not_migrated']) == (1, 299)
    assert report['errors'] == ['Contact: 299 more responses are not migrated. A run takes 1 of a form (MAX_RESPONSES_PER_FORM).']
    assert (report['status'], run.returncode) == ('completed_with_errors', 1)
    assert run.stdout.strip().splitlines()[-1] == 'Responses Not Migrated: 299'
