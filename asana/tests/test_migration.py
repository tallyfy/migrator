#!/usr/bin/env python3
"""Asana migrator tests.

These exercise the transformers and validator directly. The orchestrator is
deliberately not constructed: AsanaMigrationOrchestrator requires live tokens
(asana_token, tallyfy_token, tallyfy_org_id) and builds real API clients, so a
meaningful orchestrator test needs fixtures this repo does not have yet.

The previous version of this file asserted against an API that never existed --
`VendorMigrationOrchestrator`, `_run_discovery_phase`, `.vendor_client` -- so it
could not even be collected. It looked like coverage while providing none.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.api.asana_client import AsanaClient
from src.transformers.field_transformer import FieldTransformer
from src.transformers.template_transformer import TemplateTransformer
from src.transformers.user_transformer import UserTransformer
from src.utils.validator import MigrationValidator


class TestUserTransformer(unittest.TestCase):
    """Asana user -> Tallyfy member."""

    def setUp(self):
        self.transformer = UserTransformer()

    def test_email_is_read_from_the_asana_key_and_written_to_the_tallyfy_key(self):
        """Regression: the address must survive the key change.

        Asana returns it under `email` (opt_fields in asana_client.py:162);
        Tallyfy wants it under `text`. This transformer used to READ "text" from
        the Asana object, so every migrated member carried an empty email and
        nothing failed loudly.
        """
        result = self.transformer.transform_user({
            'gid': '123',
            'name': 'Jane Doe',
            'email': 'jane@example.com',
        })

        self.assertEqual(result['text'], 'jane@example.com')

    def test_a_full_name_is_split_into_first_and_last(self):
        result = self.transformer.transform_user({
            'gid': '123', 'name': 'Jane Doe', 'email': 'jane@example.com',
        })
        self.assertEqual(result['first_name'], 'Jane')
        self.assertEqual(result['last_name'], 'Doe')

    def test_a_single_word_name_leaves_the_last_name_empty(self):
        result = self.transformer.transform_user({
            'gid': '123', 'name': 'Prince', 'email': 'prince@example.com',
        })
        self.assertEqual(result['first_name'], 'Prince')
        self.assertEqual(result['last_name'], '')

    def test_users_default_to_member(self):
        result = self.transformer.transform_user({
            'gid': '123', 'name': 'Jane Doe', 'email': 'jane@example.com',
        })
        self.assertEqual(result['role'], 'member')

    def test_a_guest_workspace_membership_makes_a_guest(self):
        result = self.transformer.transform_user(
            {'gid': '123', 'name': 'Jane Doe', 'email': 'jane@example.com'},
            workspace_membership={'is_guest': True},
        )
        self.assertEqual(result['role'], 'guest')

    def test_the_source_gid_is_retained_for_mapping(self):
        result = self.transformer.transform_user({
            'gid': '123', 'name': 'Jane Doe', 'email': 'jane@example.com',
        })
        self.assertEqual(result['metadata']['original_gid'], '123')
        self.assertEqual(result['metadata']['source'], 'asana')

    def test_notification_preferences_read_the_asana_email_key(self):
        prefs = self.transformer.transform_user_preferences({
            'gid': '123', 'email': 'jane@example.com',
        })
        self.assertEqual(prefs['notification_email'], 'jane@example.com')


class TestFieldTransformer(unittest.TestCase):
    """Asana custom field -> Tallyfy capture."""

    def setUp(self):
        self.transformer = FieldTransformer()

    def test_an_enum_becomes_a_dropdown_carrying_its_options(self):
        result = self.transformer.transform_custom_field_definition({
            'gid': 'f1',
            'name': 'Priority',
            'type': 'enum',
            'enum_options': [
                {'gid': '1', 'name': 'High'},
                {'gid': '2', 'name': 'Low'},
            ],
        })

        self.assertEqual(result['type'], 'dropdown')
        self.assertEqual(result['name'], 'Priority')
        self.assertEqual([o['label'] for o in result['options']], ['High', 'Low'])

    def test_an_unknown_type_falls_back_to_text_rather_than_raising(self):
        result = self.transformer.transform_custom_field_definition({
            'gid': 'f2', 'name': 'Mystery', 'type': 'not_a_real_asana_type',
        })
        self.assertEqual(result['type'], 'text')

    def test_the_source_gid_is_kept_as_the_alias(self):
        result = self.transformer.transform_custom_field_definition({
            'gid': 'f3', 'name': 'Notes', 'type': 'text',
        })
        self.assertEqual(result['alias'], 'asana_f3')


class TestSectionsOfAProject(unittest.TestCase):
    """Each task becomes a step of its section. Asana names the section inside `memberships`."""

    SECTIONS = [{'gid': 's1', 'name': 'First day'}, {'gid': 's2', 'name': 'First week'}]
    TASKS = [
        {'gid': 't1', 'name': 'Meet the team', 'memberships': [
            {'project': {'gid': 'p8', 'name': 'Ideas'}, 'section': None},
            {'project': {'gid': 'p1', 'name': 'Onboarding'}, 'section': {'gid': 's2', 'name': 'First week'}},
        ]},
        {'gid': 't2', 'name': 'Order a laptop', 'approval_status': 'pending', 'memberships': [
            {'project': {'gid': 'p9', 'name': 'Purchases'}, 'section': {'gid': 's9', 'name': 'Open'}},
            {'project': {'gid': 'p1', 'name': 'Onboarding'}, 'section': {'gid': 's1', 'name': 'First day'}},
        ]},
    ]

    def steps_of(self, layout, part='name'):
        """This part of each step of the project, with the fields of a task that our own client asks for."""
        client = AsanaClient('token', 'w1')
        client._paginate = lambda address, params: self.asked_for(self.TASKS, params['opt_fields'].split(','))
        project = {'gid': 'p1', 'name': 'Onboarding', 'layout': layout, 'team': {}}
        blueprint = TemplateTransformer().transform_project_to_blueprint(project, self.SECTIONS, client.get_tasks('p1'), [])
        return [step[part] for step in blueprint['steps']]

    def asked_for(self, answer, fields):
        """Asana gives the gid of an object, and the fields that the request names."""
        if isinstance(answer, list):
            return [self.asked_for(row, fields) for row in answer]
        if not isinstance(answer, dict):
            return answer
        inside = {name: [field.partition('.')[2] for field in fields if field.partition('.')[0] == name] for name in answer}
        return {name: self.asked_for(value, inside[name]) for name, value in answer.items() if name == 'gid' or inside[name]}

    def test_a_list_keeps_the_order_of_its_sections(self):
        self.assertEqual(self.steps_of('list'), [
            'Section: First day', 'Order a laptop', 'Section: First week', 'Meet the team'])

    def test_a_board_has_the_tasks_between_start_and_complete(self):
        self.assertEqual(self.steps_of('board'), [
            'First day - Start', 'Order a laptop', 'First day - Complete',
            'First week - Start', 'Meet the team', 'First week - Complete'])

    def test_an_approval_stays_one(self):
        self.assertEqual(self.steps_of('list', 'type'), ['task', 'approval', 'task', 'task'])


class TestTaskWithoutAName(unittest.TestCase):

    def test_does_not_stop_its_project(self):
        """In Asana a task can have an empty name."""
        project = {'gid': 'p1', 'name': 'Onboarding', 'team': {}}
        tasks = [{'gid': 't1', 'name': 'Meet the team'}, {'gid': 't2', 'name': ''}]
        blueprint = TemplateTransformer().transform_project_to_blueprint(project, [], tasks, [])
        self.assertEqual([step['name'] for step in blueprint['steps']], ['Meet the team', 'Untitled Task'])
        self.assertTrue(MigrationValidator().validate_blueprint(blueprint))


class TestMigrationValidator(unittest.TestCase):
    """Pre-migration validation."""

    def setUp(self):
        self.validator = MigrationValidator()

    def test_a_user_with_an_email_passes(self):
        """Regression: this check read "text", so it rejected every real user."""
        self.assertTrue(self.validator.validate_user({
            'gid': '123', 'name': 'Jane Doe', 'email': 'jane@example.com',
        }))

    def test_a_user_with_no_email_is_still_rejected(self):
        self.assertFalse(self.validator.validate_user({
            'gid': '123', 'name': 'Jane Doe',
        }))
        self.assertIn('User missing email address', self.validator.validation_errors)

    def test_a_user_with_no_gid_is_rejected(self):
        self.assertFalse(self.validator.validate_user({
            'name': 'Jane Doe', 'email': 'jane@example.com',
        }))


if __name__ == '__main__':
    unittest.main()
