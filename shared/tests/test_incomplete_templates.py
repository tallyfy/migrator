"""
What a migration does with a template whose steps are missing in Tallyfy.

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


def migrated(vendor, folder):
    """How many templates the report counts."""
    if vendor == 'asana':
        return newest_report(folder)['results']['projects']['migrated']
    if vendor == 'monday':
        return newest_report(folder)['summary']['migrated']['blueprints']
    parts = re.findall(r'(PROCESSES|BOARDS|APPS|DATASETS):\n  Total: 1\n  Migrated: (\d)', newest_text(folder))
    assert len(parts) == 4
    return sum(int(count) for _, count in parts)


def incomplete(folder):
    """The same words in each report, also in the one that is a text."""
    text, key = newest_text(folder), '"incomplete_templates": '
    templates, _ = json.JSONDecoder().raw_decode(text, text.index(key) + len(key))
    return templates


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


@pytest.mark.parametrize('vendor', sorted(WITHOUT_STEPS))
def test_a_template_without_steps_is_incomplete(vendor, tallyfy, tmp_path):
    template, source = WITHOUT_STEPS[vendor]
    start(vendor, tallyfy, tmp_path, SOURCE=json.dumps(source))
    assert template in [body['title'] for body in posted(tallyfy, f'{INSIDE}/checklists')]
    assert incomplete(tmp_path) == [{'template': template, 'step': '', 'reason': 'The source gave no steps for it.'}]
    assert migrated(vendor, tmp_path) == len(TEMPLATES[vendor]) - 1
    assert posted(tallyfy, f'{INSIDE}/runs') == []


@pytest.mark.parametrize('refuses, started', [(False, 1), (True, 0)], ids=['complete', 'incomplete'])
class TestProcessOfATemplate:

    def test_kissflow_starts_it_only_from_a_complete_one(self, refuses, started, tallyfy, tmp_path):
        tallyfy.refuses_steps = refuses
        start('kissflow', tallyfy, tmp_path)
        assert len(posted(tallyfy, f'{INSIDE}/runs')) == started
        counted = re.search(r'\nINSTANCES:\n.*\n  Migrated: (\d)', newest_text(tmp_path))
        assert int(counted.group(1)) == started

    def test_monday_skips_the_items_of_an_incomplete_one(self, refuses, started, tallyfy, tmp_path):
        tallyfy.refuses_steps = refuses
        start('monday', tallyfy, tmp_path, *SWITCHES['monday'])
        assert newest_report(tmp_path)['summary']['skipped']['processes'] == 1 - started
