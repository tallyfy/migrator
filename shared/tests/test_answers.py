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
