"""
What a migration does with the steps of a template, and with a template whose steps are
missing in Tallyfy.

Tallyfy refuses them, or the source gives none. Each migrator runs from its command line,
as in test_missing_members.py. It doesn't count such a template as migrated, names it in
the report, and starts no process from it.
"""

import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_missing_members import INSIDE, newest_report, newest_text, posted, start, tallyfy  # noqa: F401

# What each made-up source has: every template with its steps, in their order. The app of
# kissflow is missing, because its client can't read an app.
TEMPLATES = {
    'asana': {'Onboarding': ['Order a laptop', 'Meet the team']},
    'kissflow': {
        'Data: Suppliers': ['Select Data Operation', 'Enter/Modify Data', 'Search Records', 'Validate Data',
                            'Approve Data Change', 'Execute Operation', 'Log Operation'],
        'Purchase': ['Ask', 'Agree'],
        'Sales': ['Create New Item'],
    },
    'monday': {'Sales': ['Open', 'Process Complete']},
}
# The made-up monday gives its board for both workspaces.
SWITCHES = {'monday': ['--workspace-ids', 'w1']}
# A template without steps, and the source that gives it. A board of monday always has a step.
WITHOUT_STEPS = {
    'asana': ('Onboarding', {'get_tasks': []}),
    'kissflow': ('Purchase', {'get_process_workflow': {'Steps': []}}),
}

# A survey and a form with so many questions that each part of them becomes a step.
ADDRESS = {'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': 'Your address'}], 'validation': {'type': 'email'}}
AGE = {'family': 'open_ended', 'subtype': 'numerical', 'headings': [{'heading': 'Age'}], 'required': None}
COLOUR = {'family': 'single_choice', 'subtype': 'vertical', 'headings': [{'heading': 'Colour'}],
          'answers': {'choices': [{'id': '7', 'text': 'Red'}, {'id': '8', 'text': 'Blue'}]}}
NEEDED = {'required': {'text': 'Please answer.'}}
LONG_SURVEY = {'/surveys/s1/details': {'id': 's1', 'title': 'Contact', 'pages': [
    {'id': 'p1', 'title': 'You', 'questions': [{'id': 'q1', **ADDRESS, **NEEDED}, {'id': 'q2', **AGE}]},
    {'id': 'p2', 'title': '', 'questions': [{'id': 'q3', **COLOUR, **NEEDED}]},
    {'id': 'p3', 'title': 'Thanks', 'questions': [{'id': 'q4', 'family': 'presentation', 'subtype': 'image'}]},
]}}
LONG_FORM = {'get_form': {'id': 'f1', 'title': 'Contact', 'fields': [
    {'id': f'q{number}', 'ref': f'q{number}', 'type': kind, 'title': f'{kind} {number}', 'validations': {'required': True}}
    for number, kind in enumerate(['email', 'number', 'website', 'phone_number', 'date', 'long_text', *['short_text'] * 10])
]}}
# The templates of pipefy and process-street, and a card of pipefy.
PIPE = {'id': 'p1', 'name': 'Sales', 'phases': [{'id': 'h1', 'name': 'Open'}]}
WORKFLOW = {'id': 'w1', 'name': 'Sales'}
SOURCES = {
    'pipefy': ('pipes', {'list_pipes': [PIPE], 'get_pipe': PIPE, 'list_cards': [{'id': 'k1', 'title': 'A deal'}]}),
    'process-street': ('templates', {'list_workflows': [WORKFLOW], 'get_workflow': {**WORKFLOW, 'tasks': [{'id': 't1', 'name': 'Open'}]}}),
}
# The steps with the questions of each one, and the rules for the answers.
QUESTIONS = {
    'surveymonkey': (LONG_SURVEY, 'surveys_migrated', [
        ('You', [('Your address', ['email']), ('Age', ['numeric'])]), ('Page 2', [('Colour', None)]), ('Thanks', []),
    ]),
    'typeform': (LONG_FORM, 'forms_migrated', [
        ('Section 1', [
            ('email 0', None), ('number 1', ['numeric']), ('website 2', ['url']), ('phone_number 3', None), ('date 4', None),
            ('long_text 5', None), *((f'short_text {number}', ['max:255']) for number in range(6, 10))]),
        ('Section 2', [(f'short_text {number}', ['max:255']) for number in range(10, 16)]),
    ]),
}


def migrated(vendor, folder):
    """How many templates the report counts."""
    if vendor == 'asana':
        return newest_report(folder)['results']['projects']['migrated']
    if vendor == 'monday':
        return newest_report(folder)['summary']['migrated']['blueprints']
    parts = re.findall(r'(PROCESSES|BOARDS|APPS|DATASETS):\n  Total: 1\n  Migrated: (\d)', newest_text(folder))
    assert len(parts) == 4
    return sum(int(count) for _, count in parts)


def in_report(folder, name):
    """The list with this name. Each report has it in the same words, also the one that is a text."""
    text, key = newest_text(folder), f'"{name}": '
    entries, _ = json.JSONDecoder().raw_decode(text, text.index(key) + len(key))
    return entries


def incomplete(folder):
    return in_report(folder, 'incomplete_templates')


@pytest.mark.parametrize('vendor', sorted(TEMPLATES))
class TestStepsOfAMigration:

    def test_follow_their_template(self, vendor, tallyfy, tmp_path):
        start(vendor, tallyfy, tmp_path, *SWITCHES.get(vendor, []))
        made = [(where, body['title']) for method, where, body in tallyfy.requests
                if method == 'POST' and where.startswith(f'{INSIDE}/checklists') and 'title' in body]
        expected = []
        for template, steps in TEMPLATES[vendor].items():
            expected += [(f'{INSIDE}/checklists', template), *((f'{INSIDE}/checklists/c1/steps', step) for step in steps)]
        assert made == expected
        assert migrated(vendor, tmp_path) == len(TEMPLATES[vendor])
        assert incomplete(tmp_path) == []

    def test_leave_the_template_incomplete_when_tallyfy_refuses_them(self, vendor, tallyfy, tmp_path):
        tallyfy.refuses_steps = True
        start(vendor, tallyfy, tmp_path, *SWITCHES.get(vendor, []))
        assert incomplete(tmp_path) == [
            {'template': template, 'step': step, 'reason': 'The title is not allowed.'}
            for template, steps in TEMPLATES[vendor].items() for step in steps]
        assert migrated(vendor, tmp_path) == 0


@pytest.mark.parametrize('vendor', sorted(QUESTIONS))
def test_the_questions_of_each_part_go_with_its_step(vendor, tallyfy, tmp_path):
    source, counted, parts = QUESTIONS[vendor]
    start(vendor, tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]', SOURCE=json.dumps(source))
    steps = posted(tallyfy, f'{INSIDE}/checklists/c1/steps')
    assert [(step['title'], [(field['label'], field.get('field_validation')) for field in step.get('captures', [])]) for step in steps] == [
        *parts, ('Validate Submission', []), ('Process Data', [])]
    report = newest_report(tmp_path)
    assert report['statistics'][counted] == 1
    # The answers only fit the kick-off form, and this template has none. The report says so.
    (error,) = report['errors']
    assert 'no kick-off fields' in error


@pytest.mark.parametrize('vendor', sorted(WITHOUT_STEPS))
def test_a_template_without_steps_is_incomplete(vendor, tallyfy, tmp_path):
    template, source = WITHOUT_STEPS[vendor]
    start(vendor, tallyfy, tmp_path, SOURCE=json.dumps(source))
    assert template in [body['title'] for body in posted(tallyfy, f'{INSIDE}/checklists')]
    assert incomplete(tmp_path) == [{'template': template, 'step': '', 'reason': 'The source gave no steps for it.'}]
    assert migrated(vendor, tmp_path) == len(TEMPLATES[vendor]) - 1
    assert posted(tallyfy, f'{INSIDE}/runs') == []


@pytest.mark.parametrize('refuses, errors', [(False, []), (True, ['Sales: The title is not allowed.'])], ids=['complete', 'incomplete'])
@pytest.mark.parametrize('vendor', sorted(SOURCES))
def test_a_template_that_lacks_a_step_is_an_error(vendor, refuses, errors, tallyfy, tmp_path):
    phase, source = SOURCES[vendor]
    tallyfy.refuses_steps = refuses
    start(vendor, tallyfy, tmp_path, SOURCE=json.dumps(source))
    assert newest_report(tmp_path)['results'][phase] == {
        'total': 1, 'successful': 1 - len(errors), 'failed': len(errors), 'errors': errors}


def test_process_street_names_a_run_that_fails(tallyfy, tmp_path):
    run = {'id': 'k1', 'name': 'A deal', 'workflowId': 'w1'}
    start('process-street', tallyfy, tmp_path, SOURCE=json.dumps({**SOURCES['process-street'][1], 'list_checklists': [run]}))
    assert newest_report(tmp_path)['results']['instances'] == {
        'total': 1, 'successful': 0, 'failed': 1, 'errors': ['A deal: The selected checklist id is invalid.']}
    assert {process['name'] for process in posted(tallyfy, f'{INSIDE}/runs')} == {'A deal'}


@pytest.mark.parametrize('refuses, started', [(False, 1), (True, 0)], ids=['complete', 'incomplete'])
class TestProcessOfATemplate:

    def test_kissflow_starts_it_only_from_a_complete_one(self, refuses, started, tallyfy, tmp_path):
        tallyfy.refuses_steps = refuses
        start('kissflow', tallyfy, tmp_path)
        assert len(posted(tallyfy, f'{INSIDE}/runs')) == started
        counted = re.search(r'\nINSTANCES:\n.*\n  Migrated: (\d)', newest_text(tmp_path))
        assert int(counted.group(1)) == started

    def test_pipefy_starts_it_only_from_a_complete_one(self, refuses, started, tallyfy, tmp_path):
        tallyfy.refuses_steps = refuses
        start('pipefy', tallyfy, tmp_path, SOURCE=json.dumps(SOURCES['pipefy'][1]))
        assert [process['checklist_id'] for process in posted(tallyfy, f'{INSIDE}/runs')] == ['c1'] * started

    def test_monday_skips_the_items_of_an_incomplete_one(self, refuses, started, tallyfy, tmp_path):
        tallyfy.refuses_steps = refuses
        start('monday', tallyfy, tmp_path, *SWITCHES['monday'])
        assert newest_report(tmp_path)['summary']['skipped']['processes'] == 1 - started
