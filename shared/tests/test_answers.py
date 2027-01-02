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


@pytest.mark.parametrize('inside, prerun', [
    ([{'id': 'q1', 'type': 'short_text', 'title': 'First name', 'validations': {'required': False}},
      {'id': 'q2', 'type': 'email', 'title': 'Email', 'validations': {'required': True}}], {'f0': 'Zoe', 'f1': 'zoe@example.com'}),
    ([], {'f0': 'Zoe'}),
])
def test_typeform_with_a_contact_question(inside, prerun, tallyfy, tmp_path):
    """An answer names the question inside. Without any inside, the contact question is a field of its own."""
    answers = [{'type': 'text', 'text': 'Zoe', 'field': {'id': 'q1' if inside else 'c1', 'type': 'short_text'}},
               {'type': 'email', 'email': 'zoe@example.com', 'field': {'id': 'q2', 'type': 'email'}}][:len(prerun)]
    typeform(tallyfy, tmp_path, [
        {'id': 'c1', 'type': 'contact_info', 'title': 'About you', 'validations': {'required': True}, 'properties': {'fields': inside}}], answers)
    assert (started(tallyfy), newest_report(tmp_path)['errors']) == ([prerun], [])
    template, = posted(tallyfy, f'{INSIDE}/checklists')
    assert [(field['label'], field['required'], 'About you' in field.get('guidance', '')) for field in template['prerun']] == (
        [(field['title'], field['validations']['required'], True) for field in inside] or [('About you', True, False)])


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


RANGES, SPACES, EQUAL = ['1-5', '6-10', '11-20'], ['Good ', ' Bad'], ['Good', 'Bad', 'Bad']


@pytest.mark.parametrize('in_start_form', [True, False])
@pytest.mark.parametrize('kind, options, picked, value, gone', [
    ('checklist_vertical', ['Kitchen', 'Bath'], ['Kitchen', 'Cellar'], None, 'Cellar'),
    ('checklist_vertical', RANGES, ['1-5', '2'], None, '2'),
    ('select', RANGES, '2', None, '2'),
    ('radio_vertical', RANGES, '2', None, '2'),
    ('checklist_vertical', SPACES, SPACES, [{'id': 1, 'text': 'Good', 'selected': True}, {'id': 2, 'text': 'Bad', 'selected': True}], None),
    ('select', SPACES, ' Bad', {'id': 2, 'text': 'Bad'}, None),
    ('radio_vertical', SPACES, 'Good ', 'Good', None),
    ('select', EQUAL, 'Bad', {'id': 2, 'text': 'Bad'}, None),
])
def test_pipefy_with_a_choice(kind, options, picked, value, gone, in_start_form, tallyfy, tmp_path):
    """Somebody can take a choice out of a pipe after it was picked. The card isn't complete without it."""
    field = {'id': 'rooms', 'label': 'Rooms', 'type': kind, 'options': options}
    answer = {'value': json.dumps(picked), 'array_value': picked} if isinstance(picked, list) else {'value': picked}
    cards = pipefy(tallyfy, tmp_path, *([field], []) if in_start_form else ([], [field]), {'rooms': answer})
    assert (cards['successful'], cards['failed']) == ((0, 1) if gone else (1, 0))
    assert [f"Rooms: {gone}'" in error for error in cards['errors']] == ([True] if gone else [])
    sent = started(tallyfy) if in_start_form else [body['taskdata'] for method, _, body in tallyfy.requests if method == 'PUT']
    assert sent == ([] if gone else [{'f0' if in_start_form else 's0': value}])


PICKED = {'Clean': {'id': 1, 'text': 'Clean', 'selected': True}}
DUSTY = 'Response r1: Tallyfy has no place for this answer. Kitchen: Dusty'
NO_TEXT = {'id': 'c1', 'ref': 'x'}
FILES = ['https://example.com/files/plan.pdf', 'https://example.com/files/photo.png']
LINKS = [{'filename': url.split('/')[-1], 'source': 'url', 'subject': {}, 'uploaded_from': '', 'url': url} for url in FILES]


@pytest.mark.parametrize('kind, several, answer, value, error', [
    ('multiple_choice', False, {'type': 'choice', 'choice': {'id': 'c2', 'ref': 'x', 'label': 'Dirty'}}, 'Dirty', None),
    ('multiple_choice', False, {'type': 'choice', 'choice': {'other': 'Dusty'}}, None, DUSTY),
    ('multiple_choice', False, {'type': 'choice', 'choice': {'id': 'c3', 'label': 'Gone'}}, 'no process', 'Kitchen: Gone'),
    ('dropdown', False, {'type': 'choice', 'choice': {'id': 'c3', 'label': 'Gone'}}, 'no process', 'Kitchen: Gone'),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'labels': ['Clean'], 'other': 'Dusty'}}, [PICKED['Clean']], DUSTY),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'other': 'Dusty'}}, None, DUSTY),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'labels': ['Clean', 'Gone']}}, 'no process', 'Kitchen: Gone'),
    ('multiple_choice', False, {'type': 'choice', 'choice': {'other': ''}}, None, None),
    ('multiple_choice', False, {'type': 'choice', 'choice': NO_TEXT}, 'no process', 'Kitchen: {"id": "c1", "ref": "x"}'),
    ('dropdown', False, {'type': 'choice', 'choice': NO_TEXT}, 'no process', 'Kitchen: {"id": "c1", "ref": "x"}'),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'ids': ['c1']}}, 'no process', 'Kitchen: {"ids": ["c1"]}'),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'ids': ['c1'], 'refs': ['x']}}, 'no process', 'Kitchen: x'),
    ('multiple_choice', True, {'type': 'choices', 'choices': {'labels': []}}, None, None),
    ('checkbox', False, {'type': 'choices', 'choices': [{'label': 'Clean', **NO_TEXT}]}, [PICKED['Clean']], None),
    ('checkbox', False, {'type': 'choices', 'choices': [NO_TEXT]}, 'no process', 'Kitchen: {"id": "c1", "ref": "x"}'),
    ('yes_no', False, {'type': 'boolean', 'boolean': True}, 'Yes', None),
    ('yes_no', False, {'type': 'boolean', 'boolean': False}, 'No', None),
    ('legal', False, {'type': 'boolean', 'boolean': True}, 'I Accept', None),
    ('legal', False, {'type': 'boolean', 'boolean': False}, 'I Decline', None),
    ('file_upload', False, {'type': 'file_url', 'file_url': FILES[0]}, LINKS[:1], None),
    ('file_upload', False, {'type': 'file_urls', 'file_urls': FILES}, LINKS, None),
])
def test_typeform_with_each_kind_of_answer(kind, several, answer, value, error, tallyfy, tmp_path):
    properties = {'allow_multiple_selection': several, 'allow_other_choice': True, 'choices': [{'label': 'Clean'}, {'label': 'Dirty'}]}
    question = {'id': 'q1', 'type': kind, 'title': 'Kitchen',
                'properties': properties if kind in ('multiple_choice', 'dropdown', 'checkbox') else {}}
    run = typeform(tallyfy, tmp_path, [question], [{**answer, 'field': {'id': 'q1', 'type': kind, 'ref': 'x'}}])
    assert started(tallyfy) == ([] if value == 'no process' else [{'f0': value} if value else None])
    errors = newest_report(tmp_path)['errors']
    assert [error in given and given.startswith('Response r1: ') for given in errors] == ([True] if error else [])
    assert run.returncode == (1 if error else 0)


@pytest.mark.parametrize('empty', [
    {'answers': None}, {'hidden': None}, {'hidden': {'email': None, 'name': None}}, {'metadata': None}, {'response_id': None}, {'response_id': None, 'token': 'k1'},
    dict.fromkeys(['calculated', 'variables', 'landed_at', 'submitted_at', 'completed', 'token']),
], ids=lambda empty: '-'.join(empty))
def test_typeform_with_null_in_a_response(empty, tallyfy, tmp_path):
    """It stops neither the run nor the response after it."""
    response = {'response_id': 'r2', 'answers': [{'type': 'text', 'text': 'Zoe', 'field': {'id': 'q1', 'type': 'short_text'}}]}
    first = {**response, 'response_id': 'r1', **empty}
    run = typeform(tallyfy, tmp_path, [{'id': 'q1', 'type': 'short_text', 'title': 'Name'}], None, total_items=2, items=[first, response])
    assert started(tallyfy) == [None if 'answers' in empty else {'f0': 'Zoe'}, {'f0': 'Zoe'}]
    names = [f"Response from Anonymous - {number or ''}".strip() for number in (first['response_id'] or first.get('token'), 'r2')]
    assert [process['name'] for process in posted(tallyfy, f'{INSIDE}/runs')] == names
    assert (newest_report(tmp_path)['errors'], run.returncode) == ([], 0)


def test_typeform_with_an_answer_to_a_question_that_is_gone(tallyfy, tmp_path):
    answers = [{'type': 'text', 'text': 'Zoe', 'field': {'id': 'q1', 'type': 'short_text'}},
               {'type': 'choice', 'choice': {'other': 'Dusty'}, 'field': {'id': 'q9', 'type': 'multiple_choice'}}]
    typeform(tallyfy, tmp_path, [{'id': 'q1', 'type': 'short_text', 'title': 'Name'}], answers)
    assert started(tallyfy) == [{'f0': 'Zoe'}]
    assert newest_report(tmp_path)['errors'] == ['Response r1: Tallyfy has no place for this answer. q9: Dusty']


@pytest.mark.parametrize('kind, several, labels, picked, value, gone', [
    ('multiple_choice', False, ['2', '4', '6'], '1', None, '1'),
    ('dropdown', False, ['2', '4', '6'], '1', None, '1'),
    ('multiple_choice', True, ['2', '4', '6'], ['2', '3'], None, '3'),
    ('dropdown', False, RANGES, '2', None, '2'),
    ('multiple_choice', False, ['2', '4', '6'], '2', '2', None),
    ('dropdown', False, ['2', '4', '6'], '2', {'id': 1, 'text': '2'}, None),
    ('multiple_choice', False, SPACES, 'Good ', 'Good', None),
    ('dropdown', False, SPACES, ' Bad', {'id': 2, 'text': 'Bad'}, None),
    ('multiple_choice', True, SPACES, SPACES, [{'id': 1, 'text': 'Good', 'selected': True}, {'id': 2, 'text': 'Bad', 'selected': True}], None),
    ('multiple_choice', False, EQUAL, 'Bad', 'Bad', None),
    ('dropdown', False, EQUAL, 'Bad', {'id': 2, 'text': 'Bad'}, None),
])
def test_typeform_finds_a_choice_by_its_text(kind, several, labels, picked, value, gone, tallyfy, tmp_path):
    """A choice that is gone can be a number. That isn't the place of another choice."""
    choices = [{'id': f'c{label}', 'ref': f'r-{label}', 'label': label} for label in labels]
    question = {'id': 'q1', 'type': kind, 'title': 'Kitchen', 'properties': {'allow_multiple_selection': several, 'choices': choices}}
    answer = {'type': 'choices', 'choices': {'labels': picked}} if several else {'type': 'choice', 'choice': {'label': picked}}
    typeform(tallyfy, tmp_path, [question], [{**answer, 'field': {'id': 'q1', 'type': kind}}])
    assert started(tallyfy) == ([] if gone else [{'f0': value}])
    assert [f"Kitchen: {gone}'" in error for error in newest_report(tmp_path)['errors']] == ([True] if gone else [])


def test_typeform_says_how_many_responses_it_leaves(tallyfy, tmp_path):
    answer = {'type': 'text', 'text': 'Zoe', 'field': {'id': 'q1', 'type': 'short_text'}}
    run = typeform(tallyfy, tmp_path, [{'id': 'q1', 'type': 'short_text', 'title': 'Name'}], [answer], total_items=300)
    report = newest_report(tmp_path)
    assert (report['statistics']['responses_migrated'], report['statistics']['responses_not_migrated']) == (1, 299)
    assert report['errors'] == ['Contact: 299 more responses are not migrated. A run takes 1 of a form (MAX_RESPONSES_PER_FORM).']
    assert (report['status'], run.returncode) == ('completed_with_errors', 1)
    assert run.stdout.strip().splitlines()[-1] == 'Responses Not Migrated: 299'


def surveymonkey(tallyfy, folder, questions, responses, **settings):
    """Runs surveymonkey. The responses are the pages of its answer, each with the answers by the id of the question."""
    total = sum(len(page) for page in responses)
    pages = [{
        'total': total, 'links': {'next': 'https://example.com'} if number < len(responses) else {}, 'data': [
            {'id': response, 'pages': [{'id': 'p1', 'questions': [{'id': question, 'answers': answers} for question, answers in given.items()]}]}
            for response, given in page.items()],
    } for number, page in enumerate(responses, 1)]
    return start('surveymonkey', tallyfy, folder, RESPONDENTS='["zoe@example.com"]', **settings, SOURCE=json.dumps({
        '/surveys/s1/details': {'id': 's1', 'title': 'Contact', 'pages': [{'id': 'p1', 'questions': questions}]},
        '/surveys/s1/responses/bulk': pages,
    }))


def texts(*headings):
    return [{'id': f'q{number}', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': heading}]}
            for number, heading in enumerate(headings)]


@pytest.mark.parametrize('headings, answered, prerun', [
    (['Name', 'Town'], ['q0', 'q1'], {'f0': 'answer to q0', 'f1': 'answer to q1'}),
    (['<strong>Name</strong>', 'Town '], ['q0', 'q1'], {'f0': 'answer to q0', 'f1': 'answer to q1'}),
    (['Why?', 'Why?'], ['q0', 'q1'], None),
    (['Why?', 'Why?'], ['q0'], None),
    (['Why?', 'Why?'], ['q1'], None),
    (['<b>Why?</b>', 'Why?'], ['q1'], None),
])
def test_surveymonkey_with_equal_headings(headings, answered, prerun, tallyfy, tmp_path):
    """Another response answers only the last question, so it becomes a process in each case."""
    run = surveymonkey(tallyfy, tmp_path, texts(*headings, 'Age'), [{
        'r0': {question: [{'text': f'answer to {question}'}] for question in answered}, 'r1': {'q2': [{'text': '41'}]}}])
    assert started(tallyfy) == [*([prerun] if prerun else []), {'f2': '41'}]
    report = newest_report(tmp_path)
    assert ['"Why?"' in error and error.startswith('Response r0: ') for error in report['errors']] == ([] if prerun else [True])
    assert (report['status'], run.returncode) == (('completed', 0) if prerun else ('completed_with_errors', 1))
    assert [f'Created process for response {response}' in run.stdout + run.stderr for response in ('r0', 'r1')] == [bool(prerun), True]


CHOICES = [{'id': '5001', 'text': 'Good'}, {'id': '5002', 'text': 'Bad'}]
ROWS = [{'id': '7001', 'text': 'Kitchen'}, {'id': '7002', 'text': 'Bath'}]
COLUMNS = [{'id': '8001', 'text': 'Price', 'choices': CHOICES}, {'id': '8002', 'text': 'Size', 'choices': [{'id': '5003', 'text': 'Big'}]}]
OTHER, COMMENT = {'id': '5009', 'text': 'Other', 'is_answer_choice': True}, {'id': '5009', 'text': 'Why?', 'is_answer_choice': False}
WROTE = {'other_id': '5009', 'text': 'Dusty'}
GOOD, BAD, DROPDOWN = {'choice_id': '5001'}, {'choice_id': '5002'}, {'id': 5002, 'text': 'Bad'}


@pytest.mark.parametrize('family, subtype, parts, answers, value, dusty', [
    ('single_choice', 'vertical', {}, [BAD], 'Bad', False),
    ('single_choice', 'vertical', {'other': OTHER}, [WROTE], 'Other', True),
    ('single_choice', 'vertical', {'other': COMMENT}, [BAD, WROTE], 'Bad', True),
    ('single_choice', 'vertical', {'other': [COMMENT]}, [WROTE], None, True),
    ('single_choice', 'vertical', {'other': [OTHER]}, [WROTE], 'Other', True),
    ('single_choice', 'menu', {}, [BAD], DROPDOWN, False),
    ('single_choice', 'menu', {'other': COMMENT}, [BAD, WROTE], DROPDOWN, True),
    ('multiple_choice', 'vertical', {}, [GOOD], [{'id': 5001, 'text': 'Good', 'selected': True}], False),
    ('multiple_choice', 'vertical', {'other': COMMENT}, [GOOD, BAD, WROTE],
     [{'id': 5001, 'text': 'Good', 'selected': True}, {**DROPDOWN, 'selected': True}], True),
    ('matrix', 'single', {'rows': ROWS}, [{'row_id': '7001', **GOOD}, {'row_id': '7002', **BAD}], 'Kitchen: Good\nBath: Bad', False),
    ('matrix', 'rating', {'rows': [{'id': '7001', 'text': ''}], 'choices': [{'id': '5001', 'text': '', 'weight': 4}]},
     [{'row_id': '7001', **GOOD}], '4', False),
    ('matrix', 'ranking', {'rows': ROWS, 'choices': [{'id': '5001', 'text': '1'}, {'id': '5002', 'text': '2'}]},
     [{'row_id': '7001', **BAD}, {'row_id': '7002', **GOOD}], 'Kitchen: 2\nBath: 1', False),
    ('matrix', 'menu', {'rows': ROWS, 'cols': COLUMNS, 'choices': None},
     [{'row_id': '7001', 'col_id': '8001', **BAD}, {'row_id': '7002', 'col_id': '8002', 'choice_id': '5003'}],
     'Kitchen, Price: Bad\nBath, Size: Big', False),
    ('matrix', 'single', {'rows': ROWS, 'other': COMMENT}, [{'row_id': '7001', **GOOD}, WROTE], 'Kitchen: Good\nDusty', False),
    ('demographic', 'international', {'rows': [{'id': '7001', 'type': 'name', 'text': 'Name'}, {'id': '7002', 'type': 'city', 'text': 'City'}]},
     [{'row_id': '7001', 'text': 'Zoe'}, {'row_id': '7002', 'text': 'Oslo'}], 'Name: Zoe\nCity: Oslo', False),
    ('open_ended', 'multi', {'rows': ROWS}, [{'row_id': '7002', 'text': 'Cold'}], 'Bath: Cold', False),
    ('datetime', 'date_only', {'rows': ROWS[:1]}, [{'row_id': '7001', 'text': '03/04/2026'}], '03/04/2026', False),
    ('file_upload', 'file_upload', {}, [{'download_url': url, 'content_type': 'x'} for url in FILES], LINKS, False),
])
def test_surveymonkey_with_each_kind_of_answer(family, subtype, parts, answers, value, dusty, tallyfy, tmp_path):
    """Its answers have ids. The process has the texts that the survey has for them."""
    question = {'id': 'q1', 'family': family, 'subtype': subtype, 'headings': [{'heading': 'Rooms'}], 'answers': {'choices': CHOICES, **parts}}
    run = surveymonkey(tallyfy, tmp_path, [question], [{'r1': {'q1': answers}}])
    assert started(tallyfy) == [{'f0': value} if value else None]
    assert newest_report(tmp_path)['errors'] == (['Response r1: Tallyfy has no place for this answer. Rooms: Dusty'] if dusty else [])
    assert run.returncode == (1 if dusty else 0)


@pytest.mark.parametrize('subtype, texts_of_choices, picked, value', [
    ('vertical', ['5003', 'Bad'], '5003', None),
    ('menu', ['5003', 'Bad'], '5003', None),
    ('vertical', SPACES, '5001', 'Good'),
    ('menu', SPACES, '5002', {'id': 5002, 'text': 'Bad'}),
    ('vertical', ['Bad', 'Bad'], '5002', 'Bad'),
    ('menu', ['Bad', 'Bad'], '5002', {'id': 5001, 'text': 'Bad'}),
])
def test_surveymonkey_finds_a_choice_by_its_id(subtype, texts_of_choices, picked, value, tallyfy, tmp_path):
    """Choice 5003 is gone, and the text of another one is its number."""
    choices = [{'id': str(number), 'text': text} for number, text in enumerate(texts_of_choices, 5001)]
    question = {'id': 'q1', 'family': 'single_choice', 'subtype': subtype, 'headings': [{'heading': 'Rooms'}], 'answers': {'choices': choices}}
    surveymonkey(tallyfy, tmp_path, [question], [{'r1': {'q1': [{'choice_id': picked}]}}])
    assert started(tallyfy) == ([{'f0': value}] if value else [])
    assert ['Rooms: {"choice_id": "5003"}' in error for error in newest_report(tmp_path)['errors']] == ([] if value else [True])


@pytest.mark.parametrize('settings, names, left', [({}, ['Ada', 'Bo', 'Cy'], 0), ({'MAX_RESPONSES_PER_SURVEY': '2'}, ['Ada', 'Bo'], 1)])
def test_surveymonkey_reads_all_pages(settings, names, left, tallyfy, tmp_path):
    answers = [{'r1': {'q0': [{'text': 'Ada'}]}, 'r2': {'q0': [{'text': 'Bo'}]}}, {'r3': {'q0': [{'text': 'Cy'}]}}]
    run = surveymonkey(tallyfy, tmp_path, texts('Name'), answers, **settings)
    assert started(tallyfy) == [{'f0': name} for name in names]
    report = newest_report(tmp_path)
    assert report['statistics']['responses_not_migrated'] == left
    assert report['errors'] == ([f'Contact: {left} more responses are not migrated. A run takes 2 of a survey.'] if left else [])
    assert f"(max {settings.get('MAX_RESPONSES_PER_SURVEY', 'all')} per survey)" in run.stdout + run.stderr
    assert run.stdout.strip().splitlines()[-1] == f'Responses Not Migrated: {left}'
