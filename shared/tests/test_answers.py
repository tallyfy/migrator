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
