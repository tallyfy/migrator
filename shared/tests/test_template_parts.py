"""
Each part of a template arrives in Tallyfy, or the report names it as left out.

Every text of the made-up sources below stands between two ~, and every number is one from
9000 to 9099, so the test can count them without knowing the shape of anything. A number
inside a text says where it has to stand in the template, and "must" marks a field that
needs an answer. The server refuses each name that Tallyfy would ignore.

The migrators that make templates run from their command line. In the other ten, main.py
doesn't get that far, so here their transformer hands its template to their client.
"""

import copy
import importlib
import json
import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_incomplete_templates import SWITCHES, in_report
from test_missing_members import INSIDE, REPO_ROOT, posted, start, tallyfy  # noqa: F401
from test_tallyfy_queries import MEMBER_VENDORS, REPORT_VENDORS, build_client
from shared.capture_shapes import read_capture
from shared.templates import NOT_SHOWN, REST_NOT_SHOWN, WAS_PUBLIC, left_out, step_body

# Seven migrators have one and the same transformer.
TEMPLATE = {'id': 't1', 'name': '~1 title~', 'description': '~about~', 'steps': [
    {'name': '~2 order~', 'description': '~how~', 'assignee': '~who~', 'due_date': '~when~', 'fields': [
        {'name': '~3 must~', 'type': 'email', 'required': True, 'description': '~why~', 'help_text': '~help~', 'placeholder': '~like~'},
        {'label': '~4 size~', 'type': 'radio', 'options': ['~5 small~', '~6 large~']},
        {'name': '~7 tools~', 'type': 'checkbox', 'choices': ['~8 mouse~', '~9 screen~']},
        {'name': '~10 agreed~', 'type': 'boolean'},
    ]},
    {'name': '~11 meet~', 'questions': [{'name': '~12 day~', 'type': 'date'}]},
]}
COMMON = ('template_transformer', 'TemplateTransformer', 'transform_template', TEMPLATE)
IN_PROCESS = {
    **dict.fromkeys(['basecamp', 'clickup', 'cognito-forms', 'jotform', 'nextmatter', 'trello', 'wrike'], COMMON),
    'google-forms': ('template_transformer', 'TemplateTransformer', 'transform_template', {
        'id': 't1', 'name': '~1 title~', 'description': '~about~', 'items': [
            {'itemId': 'i1', 'title': '~2 size~', 'description': '~why~', 'questionItem': {'question': {'required': True, 'choiceQuestion': {
                'type': 'RADIO', 'options': [{'value': '~small~'}, {'value': '~large~'}]}}}},
            {'itemId': 'i2', 'title': '~3 part~', 'pageBreakItem': {}},
        ]}),
    'bpmn': ('process_transformer', 'ProcessTransformer', 'transform_process', {
        'id': 'p1', 'name': '~1 title~',
        'lanes': [{'id': 'l1', 'name': '~team~', 'flow_node_refs': ['t1']}],
        'data_objects': [{'id': 'd1', 'name': '~2 invoice~'}],
        'events': [{'id': 'e1', 'name': 'Start', 'position': 'start', 'type': 'none', 'element_type': 'event'}],
        'tasks': [
            {'id': 't1', 'name': '~3 check~', 'type': 'userTask', 'documentation': '~how~', 'assignee': '~who~', 'form_fields': [
                {'id': 'f1', 'label': '~4 amount~', 'type': 'long', 'default_value': '~usual~'}]},
            {'id': 't2', 'name': '~5 pay~', 'type': 'serviceTask', 'implementation': '~where~'},
        ],
        'gateways': [], 'subprocesses': [],
        'sequence_flows': [{'id': 's1', 'source_ref': 'e1', 'target_ref': 't1'}, {'id': 's2', 'source_ref': 't1', 'target_ref': 't2'}],
    }),
    'rocketlane': ('template_transformer', 'TemplateTransformer', 'transform_template', {
        'id': 't1', 'name': '~1 title~', 'description': '~about~',
        'phases': [{'id': 'p1', 'name': '~2 begin~', 'description': '~phase~', 'order': 1, 'default_owner': '~owner~'},
                   {'id': 'p2', 'name': '~7 end~', 'order': 2}],
        'tasks': [
            {'id': 'k1', 'phase_id': 'p1', 'title': '~3 call~', 'description': '~how~', 'assigned_to': '~who~', 'custom_fields': [
                {'id': 'c1', 'label': '~4 must~', 'type': 'select', 'required': True, 'description': '~help~',
                 'options': [{'id': 'o1', 'label': '~5 yes~'}, {'id': 'o2', 'label': '~6 no~'}]}]},
            {'id': 'k2', 'phase_id': 'p2', 'title': '~8 thank~'},
        ],
        'forms': [{'id': 'f1', 'name': 'Start', 'type': 'kickoff', 'fields': [
            {'id': 'c2', 'label': '~2 must~', 'type': 'email', 'required': True}, {'id': 'c3', 'label': '~3 note~', 'type': 'text'}]}],
    }),
}

# What the methods of the source client answer. A short form becomes the kick-off form, and a
# long one becomes steps, so there is one of each.
CHOICE = {'family': 'single_choice', 'subtype': 'vertical'}
SHORT_SURVEY = {'id': 's1', 'title': '~1 title~', 'pages': [
    {'id': 'p1', 'title': '~you~', 'description': '~about~', 'questions': [
        {'id': 'q1', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': '~2 must~', 'description': '~why~'}], 'required': {'text': 'Please answer.'},
         'validation': {'type': 'integer', 'min': 9001}},
        {'id': 'q2', **CHOICE, 'headings': [{'heading': '~3 size~'}], 'answers': {'choices': [
            {'id': '7', 'text': '~4 small~'}, {'id': '8', 'text': '~5 large~', 'image': {'url': '~image~'}}], 'other': {'is_answer_choice': True, 'text': '~6 other~'}}},
        {'id': 'q3', 'family': 'matrix', 'subtype': 'rating', 'headings': [{'heading': '~7 rate~', 'description': '~hint~'}], 'answers': {
            'rows': [{'id': '1', 'text': '~row~'}], 'choices': [{'id': '2', 'text': '~column~'}]}},
        {'id': 'q4', 'family': 'demographic', 'subtype': 'us', 'headings': [{'heading': '~8 address~'}], 'answers': {'choices': [
            {'type': 'name', 'text': '~person~', 'required': True}, {'type': 'city', 'text': '~city~'}, {'type': 'zip', 'text': 'Code', 'visible': False}]}},
        {'id': 'q6', 'family': 'open_ended', 'subtype': 'numerical', 'headings': [{'heading': '~9 split~'}], 'answers': {
            'rows': [{'id': '4', 'text': '~family~'}, {'id': '5', 'text': '~friends~'}]}, 'validation': {'type': 'integer', 'sum': 9002}},
        {'id': 'q7', 'family': 'datetime', 'subtype': 'both', 'headings': [{'heading': '~10 when~'}], 'answers': {'rows': [{'id': '6', 'text': '~arrival~'}]}},
        {'id': 'q8', 'family': 'matrix', 'subtype': 'menu', 'headings': [{'heading': '~11 taste~'}], 'answers': {
            'rows': [{'id': '7', 'text': '~chocolate~'}], 'cols': [{'id': '8', 'text': '~texture~', 'choices': [{'id': '9', 'text': '~smooth~'}, {'id': '10', 'text': '~chunky~'}]}],
            'other': [{'text': '~remark~'}]}},
        {'id': 'q9', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': '~12 mood~'}], 'display_options': {
            'display_type': 'slider', 'left_label': '~sad~', 'right_label': '~happy~'}},
        {'id': 'q5', 'family': 'presentation', 'subtype': 'descriptive_text', 'headings': [{'heading': '~text~'}]},
    ]},
]}
LONG_SURVEY = {'id': 's1', 'title': '~1 title~', 'pages': [
    {'id': f'p{page}', 'title': f'~{page} page~', 'description': f'~about {page}~', 'questions': [
        {'id': f'q{page}', **CHOICE, 'headings': [{'heading': f'~{page} must~'}], 'required': {'text': 'Please answer.'},
         'answers': {'choices': [{'id': str(number), 'text': f'~{number} choice{page}~'} for number in range(page + 1, page + 4)]}}]}
    for page in range(2, 6)]}
FORM_FIELDS = [
    {'id': 'q1', 'type': 'short_text', 'title': '~2 must~', 'validations': {'required': True, 'max_length': 9001}, 'properties': {'description': '~why~'}},
    {'id': 'q8', 'type': 'long_text', 'title': '~2 story~', 'validations': {'max_length': 9003}},
    {'id': 'q9', 'type': 'number', 'title': '~2 floors~', 'validations': {'max_value': 9004}},
    {'id': 'q2', 'type': 'statement', 'title': '~text~', 'properties': {'description': '~more text~'}},
    {'id': 'q3', 'type': 'picture_choice', 'title': '~3 size~', 'properties': {'choices': [
        {'id': '7', 'label': '~4 small~'}, {'id': '8', 'label': '~5 large~', 'attachment': {'href': '~image~'}}]}},
    {'id': 'q4', 'type': 'matrix', 'title': '~rate us~', 'validations': {'required': True}, 'properties': {'description': '~all of it~', 'fields': [
        {'id': 'm1', 'type': 'multiple_choice', 'title': '~6 must~', 'properties': {'description': '~and why~', 'choices': [{'label': '~7 good~'}, {'label': '~8 bad~'}]}},
        {'id': 'm2', 'type': 'multiple_choice', 'title': '~8 must~', 'properties': {'choices': [{'label': '~8 fine~'}, {'label': '~9 poor~'}]}}]}},
    {'id': 'q5', 'type': 'group', 'title': '~9 group~', 'properties': {'description': '~about~', 'fields': [
        {'id': 'q6', 'type': 'ranking', 'title': '~10 rank~', 'properties': {'description': '~hint~', 'choices': [{'id': '9', 'label': '~11 tea~'}]}},
        {'id': 'q7', 'type': 'opinion_scale', 'title': '~12 happy~', 'properties': {'description': '~scale~', 'labels': {'left': '~left~', 'right': '~right~'}}}]}},
]
FORM = {
    'id': 'f1', 'title': '~1 title~', 'fields': FORM_FIELDS,
    'welcome_screens': [{'title': '~hello~', 'properties': {'description': '~welcome~'}}, {'title': '~hello again~'}],
    'thankyou_screens': [{'title': '~bye~', 'properties': {'description': '~thanks~'}}, {'title': '~bye again~'}],
}
LONG_FORM = {**FORM, 'logic': ['~jump~'], 'variables': {'score': 9002}, 'fields': [
    *FORM_FIELDS, *({'id': f'n{number}', 'type': 'short_text', 'title': f'~{number} more~', 'logic': [f'~leap {number}~']} for number in range(13, 24))]}
# More than 30 questions. These are grouped by what they ask, so they have another order in Tallyfy.
KINDS = ['name', 'email', 'choice', 'bill', 'colour']
COMPLEX_FORM = {**FORM, 'fields': [*FORM_FIELDS[1:2], *FORM_FIELDS[-1:], *(
    {'id': f'n{number}', 'type': 'payment' if number % 5 == 3 else 'short_text', 'title': f'~{KINDS[number % 5]} {number}~'} for number in range(31))]}
FAMILIES = ['demographic', 'single_choice', 'open_ended', 'matrix', 'slider', 'presentation']
COMPLEX_SURVEY = {'id': 's1', 'title': '~1 title~', 'pages': [
    {'id': f'p{page}', 'title': f'~page {page}~', 'description': f'~about page {page}~', 'questions': [
        {'id': f'q{page}-{number}', 'family': FAMILIES[number % 6], 'headings': [{'heading': f'~question {page}-{number}~'}], 'sorting': {'type': f'~shuffled {page}-{number}~'} if number % 6 < 5 else None,
         'answers': {'choices': [{'id': '1', 'text': f'~choice {page}-{number}~'}], 'other': {'text': f'~comment {page}-{number}~'}} if number % 6 == 1 else {}}
        for number in range(20 if page == 1 else 3)]}
    for page in range(1, 7)]}
BOARD = {
    'id': 'b1', 'name': '~1 title~', 'description': '~about~', 'board_kind': 'public', 'state': 'active', 'workspace_id': 'w1', 'permissions': 'everyone',
    'tags': [{'name': '~tag~'}], 'groups': [{'id': 'g1', 'title': '~2 group~'}, {'id': 'g2', 'title': '~3 group~'}],
    'columns': [
        {'id': 'c1', 'title': 'Name', 'type': 'name', 'settings_str': '{}'},
        {'id': 'c2', 'title': '~4 must~', 'type': 'people', 'description': '~why~', 'settings_str': '{"is_required": true}'},
        {'id': 'c3', 'title': '~5 state~', 'type': 'status', 'settings_str': '{"labels": {"0": "~6 open~", "1": "~7 done~"}}'},
        {'id': 'c4', 'title': '~8 sum~', 'type': 'numbers', 'settings_str': '{}'},
        {'id': 'c5', 'title': '~9 span~', 'type': 'timeline', 'settings_str': '{}'},
        {'id': 'c6', 'title': '~9 copy~', 'type': 'mirror', 'description': '~copied~', 'settings_str': '{"displayed_linked_columns": {"9001": ["~column~"]}}'},
        {'id': 'c7', 'title': '~9 link~', 'type': 'board_relation', 'description': '~linked~', 'settings_str': '{"boardIds": [9002, 9003]}'},
    ],
}
LIVE = {
    'asana': {
        'get_custom_fields': [
            {'gid': 'c1', 'name': '~2 budget~', 'type': 'number', 'description': '~why~'},
            {'gid': 'c2', 'name': '~3 size~', 'type': 'enum', 'enum_options': [{'gid': '8', 'name': '~4 small~'}, {'gid': '9', 'name': '~5 large~'}]},
        ],
        'get_project_details': {'gid': 'p1', 'name': '~1 title~', 'notes': '~about~', 'layout': 'list', 'team': {'name': '~team~'}},
        'get_tasks': [
            {'gid': 't1', 'name': '~6 order~', 'notes': '~how~', 'assignee': {'gid': '1', 'name': '~who~'}, 'due_on': '~when~',
             'tags': [{'gid': '5', 'name': '~tag~'}], 'num_subtasks': 9001, 'memberships': [{'section': {'gid': 's1'}}]},
            {'gid': 't2', 'name': '~7 meet~', 'approval_status': 'pending', 'memberships': [{'section': {'gid': 's2'}}]},
            {'gid': 't3', 'name': '~loose~', 'memberships': []},
        ],
        'get_sections': [{'gid': 's1', 'name': '~6 before~'}, {'gid': 's2', 'name': '~7 after~'}, {'gid': 's3', 'name': '~empty~'}],
    },
    'kissflow': {
        'get_datasets': [{'Id': 'd1', 'Name': '~1 suppliers~', 'Description': '~list~', 'Fields': [{'Id': 'f1', 'Name': '~2 city~', 'Type': 'text'}]}],
        'get_processes': [{'Id': 'p1', 'Name': '~2 title~', 'Description': '~about~', 'Category': '~kind~', 'Permissions': {'Members': ['~member~']}}],
        'get_process_fields': [
            {'Id': 'f1', 'Name': '~3 must~', 'Type': 'number', 'Required': True, 'Description': '~why~', 'Min': 9001, 'DefaultValue': '9002'},
            {'Id': 'f2', 'Name': '~4 size~', 'Type': 'dropdown', 'Options': [{'Id': '7', 'Name': '~5 small~'}, {'Id': '8', 'Name': '~6 large~'}]},
            {'Id': 'f3', 'Name': '~hidden~', 'Type': 'text', 'Description': '~hint~', 'DefaultValue': '~usual~'}],
        'get_process_workflow': {'Automations': [{'Name': '~rule~'}], 'Steps': [
            {'Id': 's1', 'Name': '~3 ask~', 'Type': 'task', 'Description': '~how~', 'Assignee': '~who~', 'SLA': 9003 * 24, 'Fields': ['f1', 'f2'], 'Conditions': '~if~'},
            {'Id': 's2', 'Name': '~4 agree~', 'Type': 'decision', 'Branches': [{'Id': 'b1', 'Name': '~5 yes~', 'Condition': '~then~'}, {'Id': 'b2', 'Name': '~6 no~'}]},
            {'Id': 's3', 'Name': '~7 tell~', 'Type': 'integration', 'Url': '~where~'},
            {'Id': 's5', 'Name': '~7 write~', 'Type': 'email', 'Subject': '~subject~', 'Body': '~letter~', 'Recipients': ['~reader~']},
            {'Id': 's4', 'Name': '~both~', 'Type': 'parallel', 'Branches': [{'Name': '~branch~', 'Tasks': [{'Name': '~7 pack~', 'Description': '~box~', 'Assignee': '~packer~'}]}]}]},
        'get_boards': [{'Id': 'b1', 'Name': '~8 board~', 'Description': '~cards~', 'Columns': [
            {'Id': 'c1', 'Name': '~9 open~', 'Description': '~column~', 'Requirements': [{'Id': 'r1', 'Name': '~10 check~'}], 'Fields': [{'Id': 'f4', 'Name': '~8 note~', 'Type': 'textarea'}], 'Rules': ['~limit~']},
            {'Id': 'c2', 'Name': '~10 done~'}]}],
        'get_apps': [],
    },
    'monday': {'get_boards': [BOARD]},
    'monday kanban': {'get_boards': [{**BOARD, 'views': [{'type': 'kanban'}]}]},
    'monday timeline': {'get_boards': [{**BOARD, 'views': [{'type': 'timeline'}]}]},
    'pipefy': {
        'list_pipes': [{'id': 'p1', 'name': 'Purchase'}],
        'get_pipe': {
            'id': 'p1', 'name': '~1 title~', 'description': '~about~', 'public': True, 'labels': [{'id': 'l1', 'name': '~tag~'}],
            'expiration_time_by_unit': 9003, 'expiration_unit': 60,
            'start_form_fields': [
                {'id': 'a', 'label': '~2 must~', 'type': 'short_text', 'required': True, 'description': '~why~', 'help': '~help~'},
                {'id': 'b', 'label': '~3 size~', 'type': 'select', 'options': ['~4 small~', '~5 large~']}],
            'phases': [
                {'id': '1', 'name': '~2 open~', 'description': '~how~', 'index': 0, 'cards_can_be_moved_to_phases': [{'id': '2', 'name': '~next~'}], 'fields': [
                    {'id': 'c', 'label': '~3 must~', 'type': 'number', 'required': True, 'min_value': 9001, 'default_value': '9002'}, {'id': 'd', 'label': '~4 day~', 'type': 'date'}]},
                {'id': '2', 'name': '~3 done~', 'description': '~end~', 'index': 1, 'done': True}],
        },
    },
    'process-street': {
        'list_workflows': [{'id': 'w1'}],
        '_make_request': {'data': {'id': 'w1', 'name': '~1 title~', 'description': '~about~', 'public': True, 'tags': ['~tag~'],
                                  'conditionalLogic': [{'if': '~first~', 'then': '~second~'}], 'webhooks': [{'url': '~address~'}],
                                  'permissions': {'canEdit': [{'email': '~editor~'}], 'canRun': ['~runner~']}}},
        'get_workflow_tasks': [
            {'id': 't1', 'name': '~2 check~', 'description': '~how~', 'dueDateConfig': {'type': 'relative', 'relativeDays': 9001}, 'stopTask': True},
            {'id': 't2', 'name': '~3 pay~', 'type': 'approval', 'assignee': {'id': '~payer~'}, 'approvers': [{'id': '~boss~'}, '~owner~'], 'dependencies': ['~before~'],
             'conditionalShow': {'fieldConditions': [{'fieldId': '~size~', 'operator': 'equals', 'value': '~big~'}], 'stepConditions': [{'stepId': '~check~'}]}}],
        'get_workflow_form_fields': [
            {'id': 'a', 'taskId': 't1', 'label': '~4 must~', 'type': 'number', 'required': True, 'helpText': '~why~', 'defaultValue': '9002', 'validation': {'min': 9003}},
            {'id': 'b', 'taskId': 't1', 'label': '~5 size~', 'type': 'select', 'options': [{'id': '7', 'label': '~6 small~'}, {'id': '8', 'label': '~7 large~'}]},
            {'id': 'c', 'taskId': 't2', 'label': '~8 day~', 'type': 'date'},
            {'id': 'e', 'taskId': 't2', 'label': '~9 parts~', 'type': 'table', 'columns': [
                {'id': '1', 'name': '~10 item~', 'type': 'text'},
                {'id': '2', 'name': '~11 size~', 'type': 'select', 'required': True, 'options': [{'id': '1', 'label': '~tiny~'}]}]},
            {'id': 'd', 'label': '~9 who~', 'type': 'text', 'conditionalLogic': {'conditions': [{'fieldId': '~asked~', 'value': '~chosen~'}]}}],
    },
    'surveymonkey': {'/surveys/s1/details': SHORT_SURVEY},
    'surveymonkey long': {'/surveys/s1/details': LONG_SURVEY},
    'surveymonkey complex': {'/surveys/s1/details': COMPLEX_SURVEY},
    'typeform': {'get_form': FORM},
    'typeform long': {'get_form': LONG_FORM},
    'typeform complex': {'get_form': COMPLEX_FORM},
}


for layout in ('board', 'timeline'):
    LIVE[f'asana {layout}'] = {**LIVE['asana'], 'get_project_details': {**LIVE['asana']['get_project_details'], 'layout': layout}}


def words(value):
    return re.findall(r'~[^~]+~|\b90\d\d\b', json.dumps(value))


def rows_of(taken):
    """The numbers of what has an order: the template and its steps, and the fields of each one with their choices."""
    yield [number for path, body in taken for number in re.findall(r'~(\d+) ', body.get('title', ''))[:1]]
    for fields in [fields_of([row]) for row in taken] + [fields_of([row for row in taken if 'label' in row[1]])]:
        texts = [text for field in fields for text in [
            field['label'], *(option.get('text') or option.get('label') for option in [*field.get('options', []), *field.get('columns', [])])]]
        yield re.findall(r'(?<=^~)\d+(?= \w+~$)', '\n'.join(texts), re.M)


def fields_of(taken):
    for path, body in taken:
        yield from [*(body.get('prerun') or []), *(body.get('captures') or []), *([body] if 'label' in body else [])]


def transformers_of(vendor, monkeypatch):
    """Imports one of its modules by name. Each migrator calls its own package src."""
    monkeypatch.syspath_prepend(os.path.join(REPO_ROOT, vendor))
    for name in [name for name in sys.modules if name == 'src' or name.startswith('src.')]:
        monkeypatch.delitem(sys.modules, name)
    return lambda module: importlib.import_module(f'src.transformers.{module}')


def transform_and_create(vendor, tallyfy, monkeypatch):
    """What main.py of this migrator would do, and its left_out."""
    module, kind, method, source = IN_PROCESS[vendor]
    transformers = transformers_of(vendor, monkeypatch)
    transformer = getattr(transformers(module), kind)()
    if source is TEMPLATE:
        transformer.field_transformer = transformers('field_transformer').FieldTransformer()
    template = getattr(transformer, method)(copy.deepcopy(source))
    client = build_client(vendor, tallyfy)
    if vendor == 'bpmn':
        client.create_checklist(template)
        return left_out(template, template['steps'], template['field'])
    fields = (template.get('kickoff_form') or {}).get('fields', [])
    client.create_checklist(template['name'], template['description'], steps=template['steps'], prerun=fields)
    return left_out(template, template['steps'], fields)


def test_every_migrator_is_here():
    vendors = [name.split()[0] for name in LIVE]
    assert sorted({*IN_PROCESS, *vendors}) == sorted(MEMBER_VENDORS + REPORT_VENDORS)
    assert sorted({*vendors}) == ['asana', 'kissflow', 'monday', 'pipefy', 'process-street', 'surveymonkey', 'typeform']


def test_process_street_asks_a_field_in_its_task(tallyfy, tmp_path):
    start('process-street', tallyfy, tmp_path, SOURCE=json.dumps(LIVE['process-street']))
    steps = [body for path, body in tallyfy.taken if path.startswith(f'{INSIDE}/checklists/c1/steps')]
    assert [body.get('title') or body['label'] for body in steps] == ['~2 check~', '~4 must~', '~5 size~', '~3 pay~', '~8 day~', '~9 parts~']


def survey_of(pages, sorting=None):
    """Takes the number of questions on each page."""
    return {'id': 's1', 'title': 'Contact', 'pages': [
        {'id': f'p{page}', 'questions': [
            {'id': f'q{page}-{number}', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': f'Question {page}-{number}'}], 'sorting': sorting}
            for number in range(count)]}
        for page, count in enumerate(pages)]}


def with_a_forgetful_ai(survey, monkeypatch):
    class Forgetful:
        enabled = True

        def make_decision(self, prompt, context):
            return {'confidence': 1, 'complexity': 'complex', 'groups': [{'name': 'First', 'start_index': 1, 'end_index': 3}]}

    transformers = transformers_of('surveymonkey', monkeypatch)
    transformer = transformers('template_transformer').TemplateTransformer(transformers('field_transformer').FieldTransformer(), Forgetful())
    return transformer.transform(copy.deepcopy(survey))


def test_the_ai_does_not_split_a_short_survey(tallyfy, tmp_path):
    """The answers of a response can't go into steps, so no process would start."""
    start('surveymonkey', tallyfy, tmp_path, ANTHROPIC_API_KEY='made-up-key', ANTHROPIC_BASE_URL=tallyfy.url, RESPONDENTS='["zoe@example.com"]', SOURCE=json.dumps({
        '/surveys/s1/details': survey_of([1]),
        '/surveys/s1/responses/bulk': {'data': [
            {'id': 'r1', 'metadata': {}, 'pages': [{'id': 'p0', 'questions': [{'id': 'q0-0', 'answers': [{'text': 'yes'}]}]}]}]}}))
    assert [list(body['prerun'].values()) for body in posted(tallyfy, f'{INSIDE}/runs')] == [['yes']]


@pytest.mark.parametrize('pages, sorting, size', [
    ([8, 7], None, 'simple'), ([8, 8], None, 'complex'), ([1, 1, 1], None, 'complex'), ([1], {'type': 'random'}, 'complex'),
], ids=['15 questions on 2 pages', '16 questions', '3 pages', 'logic'])
def test_the_ai_is_asked_about_every_other_survey(pages, sorting, size, monkeypatch):
    template = with_a_forgetful_ai(survey_of(pages, sorting), monkeypatch)
    assert template['metadata']['complexity'] == size


def test_a_question_that_the_ai_forgets_is_named(monkeypatch):
    template = with_a_forgetful_ai(LONG_SURVEY, monkeypatch)
    assert [field['label'] for field in template['steps'][0]['form_fields']] == ['~3 must~', '~4 must~']
    named, = [entry['parts'] for entry in left_out(template, template['steps']) if not entry['step']]
    assert [field['label'] for field in named['questions_not_asked']] == ['~2 must~', '~5 must~']


@pytest.mark.parametrize('source', ['typeform', 'typeform long', 'typeform complex'])
def test_an_ai_key_changes_nothing_in_typeform(source, tallyfy, tmp_path):
    """Its code called methods that its AI client never had, so with a key no form became a template."""
    created = []
    for name, settings in (('without', ''), ('with', 'ANTHROPIC_API_KEY=made-up-key\n')):
        folder = tmp_path / name
        folder.mkdir()
        (folder / '.env').write_text(settings)
        start('typeform', tallyfy, folder, SOURCE=json.dumps(LIVE[source]), RESPONDENTS='["zoe@example.com"]')
        created.append([row for row in tallyfy.taken if row[0].startswith(f'{INSIDE}/checklists')])
        tallyfy.taken.clear()
    assert created[0] == created[1] != []


def test_a_group_that_is_a_step_and_the_last_screen_of_each_form_are_not_named(monkeypatch):
    transformers = transformers_of('typeform', monkeypatch)
    transformer = transformers('template_transformer').TemplateTransformer(transformers('field_transformer').FieldTransformer())
    last = {'ref': 'default_tys', 'title': 'All done!'}
    template = transformer.transform({**LONG_FORM, 'thankyou_screens': [last]})
    assert '~9 group~' in [step['name'] for step in template['steps']]
    named = left_out(template, template['steps'])[0]['parts']
    assert named['texts_between_questions'] == [['~text~', '~more text~']]
    assert named['screens'] == [['~hello again~']]
    # Only the source gives a long text a limit.
    assert transformer.field_transformer.transform({'type': 'long_text', 'title': 'Story'})['validation'] is None


def test_only_what_somebody_misses_is_named(caplog):
    field = {
        'id': 'f1', 'label': 'Size', 'type': 'select', 'default_value': 0, 'validation': 'numeric|min:0.5|required', 'is_hidden': False,
        'is_editable': False, 'config': {'auto_save': True}, 'options': ['Small', {'id': 7, 'label': 'Large', 'color': 'red', 'order': 2}]}
    steps = [
        {'name': 'Read it', 'type': 'form', 'order': 1, 'assigned_to': 'process_owner', 'assignees_form': 'assigned_member', 'tags': [],
         'config': {'allow_comments': True, 'phase_metadata': {'phase_id': 7}}},
        {'name': 'Sign it', 'type': 'decision', 'assignees_form': 'process_owner', 'tags': ['active'], 'duration': 0, 'fields': [{'label': 'City', 'type': 'text'}, field]},
    ]
    kickoff = [
        {'label': 'Map', 'type': 'map'}, {'label': 'Town', 'type': 'text', 'options': ['Rome'], 'columns': ['Item']},
        {'label': 'Car', 'type': 'select'}, {'label': 'Bill', 'type': 'table'},
        {'label': 'Parts', 'type': 'table', 'columns': ['Name', {'name': 'Item', 'type': 'text', 'width': 90}, {'name': 'Size', 'type': 'date', 'required': True}]}]
    rules = [
        {'field': 'Size', 'value': 0}, {'field': 'City', 'value': False}, {'step': 'Sign it', 'status': 'active'},
        {'id': 'r1', 'order': 2, 'version': 3, 'wait': {'days': 0}, 'weekdays': [0, 1]}]
    hooks = [{'url': 'https://example.com', 'secret': 'hush', 'headers': {'Authorization': 'hush'}}, {'url': 'https://example.org', 'headers': {}}]
    template = {'name': 'Onboarding', 'version': 1, 'status': 'active', 'text': 'active', 'metadata': {'source': 'x'}, 'rules': rules, 'webhooks': hooks, 'is_public': False, 'kick_off_form': kickoff, 'steps': steps}
    named = left_out(template, steps, kickoff)
    assert named == [
        {'template': 'Onboarding', 'step': '', 'field': '', 'parts': {
            'text': 'active', 'rules': rules, 'webhooks': [{'url': 'https://example.com', 'secret': NOT_SHOWN, 'headers': NOT_SHOWN}, {'url': 'https://example.org'}]}},
        {'template': 'Onboarding', 'step': '', 'field': 'Map', 'parts': {'type': 'map'}},
        {'template': 'Onboarding', 'step': '', 'field': 'Town', 'parts': {'unused_options': ['Rome'], 'unused_columns': ['Item']}},
        {'template': 'Onboarding', 'step': '', 'field': 'Car', 'parts': {'made_up_options': ['Car']}},
        {'template': 'Onboarding', 'step': '', 'field': 'Bill', 'parts': {'made_up_columns': ['Bill']}},
        {'template': 'Onboarding', 'step': '', 'field': 'Parts', 'parts': {'more_about_columns': {'Size': {'type': 'date', 'required': True}}}},
        {'template': 'Onboarding', 'step': 'Sign it', 'field': '', 'parts': {'type': 'decision', 'tags': ['active']}},
        {'template': 'Onboarding', 'step': 'Sign it', 'field': 'Size', 'parts': {
            'default_value': 0, 'is_editable': False, 'validation': ['numeric', 'min:0.5'], 'more_about_options': {'Large': {'color': 'red'}}}},
    ]
    # A run that stops midway has no report.
    assert [json.loads(record.message[len('Left out: '):]) for record in caplog.records if 'Left out' in record.message] == named
    assert 'hush' not in caplog.text


@pytest.mark.parametrize('key, shown', [
    *((key, False) for key in (
        'Secret', 'apiKey', 'API_KEY', 'X-Api-Key', 'access_key', 'privateKey', 'signing_key', 'auth', 'Authorization', 'authorisation',
        'oauth2', 'credentials', 'access_token', 'tokens', 'clientSecret', 'customHeaders', 'user_password', 'passphrase', 'passcode', 'pass', 'pwd',
        'Bearer', 'cookies', 'X-Signature', 'hmac', 'sharedKey', 'Subscription-Key', 'encryption_key')),
    *((key, True) for key in ('keyword', 'author', 'authority', 'key', 'keyboard', 'tokenize', 'username', 'passed', 'bypass', 'signature_type'))])
def test_a_key_that_sounds_like_a_secret_is_named_without_its_value(key, shown, caplog):
    hook = {'url': 'https://example.com/hook', key: 'hush'}
    named, = left_out({'name': 'Onboarding'}, [{'name': 'Call', 'webhook': hook, 'integrations': [{'config': {key: ['hush']}}]}])
    assert named['parts'] == {
        'webhook': {'url': 'https://example.com/hook', key: 'hush' if shown else NOT_SHOWN},
        'integrations': [{'config': {key: ['hush'] if shown else NOT_SHOWN}}]}
    assert ('hush' in caplog.text) is shown


@pytest.mark.parametrize('pair, shown', [
    ({'name': 'Authorization', 'value': 'hush'}, {'name': 'Authorization', 'value': NOT_SHOWN}),
    ({'Key': 'api_key', 'Value': 'hush'}, {'Key': 'api_key', 'Value': NOT_SHOWN}),
    ({'name': 'City', 'value': 'Rome'}, {'name': 'City', 'value': 'Rome'}),
    ({'field': 'Token', 'value': 'Rome'}, {'field': 'Token', 'value': 'Rome'}),
])
def test_the_value_of_a_name_that_sounds_like_a_secret(pair, shown):
    named, = left_out({'name': 'Onboarding', 'webhooks': [{'parameters': [pair]}]}, [])
    assert named['parts'] == {'webhooks': [{'parameters': [shown]}]}


@pytest.mark.parametrize('address, shown', [
    ('https://example.com/hook', 'https://example.com/hook'),
    ('https://example.com/hook?token=hush', 'https://example.com/hook' + REST_NOT_SHOWN),
    ('https://zoe:hush@example.com:8080/hook', 'https://example.com:8080/hook' + REST_NOT_SHOWN),
    ('https://hush@example.com?mail=zoe@example.org', 'https://example.com' + REST_NOT_SHOWN),
    ('https://example.com/@zoe', 'https://example.com/@zoe'),
    ('https://example.com/hook#access_token=hush', 'https://example.com/hook#access_token=...' + REST_NOT_SHOWN),
    ('example.com/hook?token=hush', 'example.com/hook?token=...' + REST_NOT_SHOWN),
    ('Send x-api-key=hush with it.', 'Send x-api-key=... with it.' + REST_NOT_SHOWN),
    # In a text, the address is for a person who reads it.
    ('Watch https://example.com/video?v=7 first.', 'Watch https://example.com/video?v=7 first.'),
    ('Send it to https://zoe:hush@example.com/hook now.', 'Send it to https://example.com/hook now.' + REST_NOT_SHOWN),
    ('Mail zoe@example.com?', 'Mail zoe@example.com?'),
    ('Get https://example.com/list?page=2&api_key=hush&all=1 first.', 'Get https://example.com/list?page=2&api_key=...&all=1 first.' + REST_NOT_SHOWN),
    ('{"auth": "hush \\"hush", "author" : "Zoe", "Token":"hush"}', '{"auth": ..., "author" : "Zoe", "Token":...}' + REST_NOT_SHOWN),
    ('{"auth": {"user": "zoe", "pass": "hush"}}', '{"auth": {"user": "zoe", "pass": ...}}' + REST_NOT_SHOWN),
])
def test_a_text_is_named_without_its_password(address, shown, caplog):
    named, = left_out({'name': 'Onboarding', 'webhooks': [{'text': address}]}, [])
    assert named['parts'] == {'webhooks': [{'text': shown}]}
    assert 'hush' not in caplog.text


def test_a_very_long_word_does_not_hold_up_the_list():
    started = time.monotonic()
    left_out({'name': 'Onboarding', 'rules': 'a' * 60_000}, [])
    assert time.monotonic() - started < 3


@pytest.mark.parametrize('part', [{'active': False}, {'Active': False}, {'is_active': True}, {'enabled': False}, {'value': False}])
def test_a_switch_is_named_when_it_is_off_too(part):
    named, = left_out({'name': 'Onboarding', 'webhooks': [{'url': 'https://example.com/hook', 'is_hidden': False, **part}]}, [])
    assert named['parts'] == {'webhooks': [{'url': 'https://example.com/hook', **part}]}


def test_the_label_of_an_option_or_a_column_is_no_secret():
    named, = left_out({'name': 'Onboarding'}, [], [
        {'label': 'State', 'type': 'select', 'options': [{'id': 1, 'label': 'Authorized', 'color': 'green'}]}])
    assert named['parts'] == {'more_about_options': {'Authorized': {'color': 'green'}}}
    named, = left_out({'name': 'Onboarding'}, [], [{'label': 'Keys', 'type': 'table', 'columns': [{'name': 'Token', 'type': 'date'}]}])
    assert named['parts'] == {'more_about_columns': {'Token': {'type': 'date'}}}


@pytest.mark.parametrize('title, kind, fields, label, help_text', [
    ('name', 'type', 'form_fields', 'label', 'help_text'),
    ('name', 'type', 'fields', 'name', 'guidance'),
    ('title', 'task_type', 'field', 'title', 'description'),
])
def test_a_step_arrives_whatever_its_transformer_calls_the_parts(title, kind, fields, label, help_text):
    step = {title: 'Sign it', 'description': 'Read it first.', kind: 'approval', fields: [
        {label: 'City', help_text: 'Where you live', 'type': 'text', 'required': True}]}
    assert step_body(step) == {'title': 'Sign it', 'summary': 'Read it first.', 'step_type': 'approval', 'captures': [
        {'label': 'City', 'guidance': 'Where you live', 'field_type': 'text', 'required': True, 'position': 1}]}
    assert left_out({'name': 'Onboarding'}, [step]) == []


def test_a_title_that_is_cut_is_named():
    template, step = 'x' * 251, 'y' * 601
    assert left_out({'name': template}, [{'name': step}]) == [
        {'template': template, 'step': '', 'field': '', 'parts': {'title': template}},
        {'template': template, 'step': step[:600], 'field': '', 'parts': {'title': step}}]
    assert left_out({'name': template[1:]}, [{'name': step[1:]}]) == []


@pytest.mark.parametrize('vendor', ['pipefy', 'process-street'])
def test_a_template_that_was_public_is_named(vendor, tallyfy, tmp_path):
    start(vendor, tallyfy, tmp_path, SOURCE=json.dumps(LIVE[vendor]))
    (sent,) = posted(tallyfy, f'{INSIDE}/checklists')
    assert 'is_public' not in sent
    (named,) = [entry['parts']['is_public'] for entry in in_report(tmp_path, 'left_out') if 'is_public' in entry['parts']]
    assert named == WAS_PUBLIC


@pytest.mark.parametrize('vendor', sorted({name.split()[0] for name in LIVE}))
def test_the_parts_are_named_also_when_tallyfy_refuses(vendor, tallyfy, tmp_path):
    """Somebody then finishes the template by hand, or runs the migration again."""
    found = []
    for fault in ('nothing', 'refuses_steps', 'refuses_templates'):
        setattr(tallyfy, fault, True)
        folder = tmp_path / fault
        folder.mkdir()
        start(vendor, tallyfy, folder, *SWITCHES.get(vendor, []), SOURCE=json.dumps(LIVE[vendor]), RESPONDENTS='["zoe@example.com"]')
        found.append(in_report(folder, 'left_out'))
    assert found[0] == found[1] == found[2] != []


@pytest.mark.parametrize('vendor', ['process-street', 'rocketlane'])
def test_the_limits_of_a_number_are_not_for_its_length(vendor, monkeypatch):
    transformer = transformers_of(vendor, monkeypatch)('field_transformer').FieldTransformer()
    field = transformer.transform_field({'type': 'integer', 'label': 'Age', 'validation': {'min_value': 10, 'max_value': 100}})
    assert read_capture(field)[0]['field_validation'] == ['numeric', 'min:10', 'max:100']


@pytest.mark.parametrize('kind', ['decimal', 'integer'])
@pytest.mark.parametrize('answer, started', [('55', 1), ('5', 0), ('500', 0)])
def test_the_limits_of_a_number_in_surveymonkey_are_not_for_its_length(kind, answer, started, tallyfy, tmp_path):
    question = {'id': 'q1', 'family': 'open_ended', 'subtype': 'single', 'headings': [{'heading': 'Age'}], 'validation': {'type': kind, 'min': '10', 'max': '100'}}
    start('surveymonkey', tallyfy, tmp_path, RESPONDENTS='["zoe@example.com"]', SOURCE=json.dumps({
        '/surveys/s1/details': {'id': 's1', 'title': 'Contact', 'pages': [{'id': 'p1', 'questions': [question]}]},
        '/surveys/s1/responses/bulk': {'data': [
            {'id': 'r1', 'metadata': {}, 'pages': [{'id': 'p1', 'questions': [{'id': 'q1', 'answers': [{'text': answer}]}]}]}]}}))
    assert list(posted(tallyfy, f'{INSIDE}/runs')[0]['prerun'].values()) == [answer]
    assert len([path for path, _ in tallyfy.taken if path == f'{INSIDE}/runs']) == started


def test_a_question_of_surveymonkey_with_several_boxes(monkeypatch):
    transformer = transformers_of('surveymonkey', monkeypatch)('field_transformer').FieldTransformer()
    question = {'family': 'open_ended', 'subtype': 'numerical', 'headings': [{'heading': 'Split it'}]}
    one, two = [read_capture(transformer.transform({**question, 'answers': {'rows': rows}}))[0] for rows in (
        [{'text': 'You'}], [{'text': 'You', 'required': True}, {'text': 'Me'}, {'text': 'Nobody', 'visible': False}])]
    assert (one['field_type'], one['field_validation'], one['guidance']) == ('text', ['numeric'], 'Please give:\n- You')
    # The answers stand below each other, so they are no number.
    assert (two['field_type'], two.get('field_validation'), two['guidance']) == ('textarea', None, 'Please give:\n- You (required)\n- Me')
    address = {**question, 'family': 'demographic', 'subtype': 'address', 'answers': {'choices': [{'type': 'city'}]}}
    assert transformer.transform(address)['guidance'] == 'Please give:\n- city'
    arrival = {**question, 'family': 'datetime', 'subtype': 'both', 'answers': {'rows': [{'text': 'Arrival'}]}}
    assert transformer.transform(arrival)['guidance'] == 'Enter date and time\n- Arrival'


@pytest.mark.parametrize('is_a_choice, labels, comment', [(True, ['Red', 'Another'], None), (False, ['Red'], 'Another')])
def test_the_other_of_surveymonkey_is_a_choice_or_a_comment(is_a_choice, labels, comment, monkeypatch):
    transformer = transformers_of('surveymonkey', monkeypatch)('field_transformer').FieldTransformer()
    field = transformer.transform({
        'family': 'single_choice', 'subtype': 'vertical', 'headings': [{'heading': 'Colour'}],
        'answers': {'choices': [{'id': '1', 'text': 'Red'}], 'other': {'text': 'Another', 'is_answer_choice': is_a_choice}}})
    assert [option['label'] for option in field['options']] == labels
    assert field['comment_field'] == comment


@pytest.mark.parametrize('name', sorted([*IN_PROCESS, *LIVE]))
def test_each_part_arrives_or_is_named(name, tallyfy, tmp_path, monkeypatch):
    vendor = name.split()[0]
    if name in LIVE:
        source = LIVE[name]
        start(vendor, tallyfy, tmp_path, *SWITCHES.get(vendor, []), SOURCE=json.dumps(source), RESPONDENTS='["zoe@example.com"]')
        named = in_report(tmp_path, 'left_out')
    else:
        source = IN_PROCESS[vendor][-1]
        named = transform_and_create(vendor, tallyfy, monkeypatch)
    assert len(words(source)) == len(set(words(source))), 'A part that is there twice can be lost once.'
    taken = [(path, body) for path, body in tallyfy.taken if path.startswith(f'{INSIDE}/checklists') and 'query' not in path]
    lost = set(words(source)) - set(words(taken)) - set(words(named))
    assert lost == set()
    for row in rows_of(taken):
        assert row == sorted(row, key=int)
    for field in fields_of(taken):
        if re.fullmatch('~[^~]+~', field['label']):
            assert field['required'] is ('must' in field['label'])
