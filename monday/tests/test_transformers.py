"""Tests for Monday.com to Tallyfy transformers."""

import unittest
import json
from datetime import datetime
from src.transformers.field_transformer import FieldTransformer
from src.transformers.board_transformer import BoardTransformer
from src.transformers.user_transformer import UserTransformer
from src.transformers.instance_transformer import InstanceTransformer
from src.utils.validator import Validator


class TestFieldTransformer(unittest.TestCase):
    """Test field transformation."""
    
    def setUp(self):
        self.transformer = FieldTransformer()
    
    def test_text_field_transformation(self):
        """Test text column transformation."""
        column = {
            'id': 'text1',
            'title': 'Project Name',
            'type': 'text',
            'description': 'Enter project name'
        }
        
        result = self.transformer.transform_column(column)
        
        # Tallyfy's single-line field type is `text`; `short_text` is not one of
        # Capture::$field_types.
        self.assertEqual(result['type'], 'text')
        self.assertEqual(result['name'], 'Project Name')
        self.assertEqual(result['alias'], 'monday_text1')
    
    def test_status_field_transformation(self):
        """Test status column transformation."""
        column = {
            'id': 'status1',
            'title': 'Status',
            'type': 'status',
            'settings_str': json.dumps({
                'labels': {
                    '0': 'Not Started',
                    '1': 'In Progress',
                    '2': 'Done'
                }
            })
        }
        
        result = self.transformer.transform_column(column)
        
        self.assertEqual(result['type'], 'dropdown')
        self.assertEqual(len(result['options']), 3)
        self.assertEqual(result['options'][0]['label'], 'Not Started')
    
    def test_people_field_transformation(self):
        """Test people column transformation."""
        column = {
            'id': 'people1',
            'title': 'Assignee',
            'type': 'people'
        }
        
        result = self.transformer.transform_column(column)
        
        # The Tallyfy field type is `assignees_form`.
        self.assertEqual(result['type'], 'assignees_form')
        self.assertEqual(result['name'], 'Assignee')
    
    def test_timeline_field_transformation(self):
        """Test timeline column transformation."""
        column = {
            'id': 'timeline1',
            'title': 'Project Timeline',
            'type': 'timeline'
        }
        
        result = self.transformer.transform_column(column)
        
        self.assertEqual(result['type'], 'date')
        self.assertIn('Timeline: Start date', result['description'])
        
        # Test end date field creation
        end_field = self.transformer.create_timeline_end_field(column)
        self.assertIn('End Date', end_field['name'])
    
    def test_formula_field_transformation(self):
        """Test formula column transformation."""
        column = {
            'id': 'formula1',
            'title': 'Total Cost',
            'type': 'formula',
            'settings_str': json.dumps({
                'formula': 'SUM({cost1}, {cost2})'
            })
        }
        
        result = self.transformer.transform_column(column)
        
        self.assertTrue(result.get('readonly'))
        self.assertIn('Calculated', result['description'])
    
    def test_a_column_without_a_description(self):
        """monday gives null for it."""
        for given, text in ((None, ''), ('When', 'When')):
            column = {'id': 'c1', 'title': 'Order', 'description': given}
            fields = [self.transformer.transform_column({**column, 'type': kind}) for kind in ('timeline', 'formula', 'dependency')]
            self.assertEqual([field['description'] for field in [*fields, self.transformer.create_timeline_end_field(column)]], [
                f'{text} (Timeline: Start date)', f'Calculated: {text}', f'Dependencies: {text}', f'{text} (Timeline: End date)'])

    def test_a_long_text_has_room_for_it(self):
        """A short text takes 200 characters in Tallyfy."""
        self.assertEqual(self.transformer.transform_column({'id': 'c1', 'title': 'Notes', 'type': 'long_text'})['type'], 'textarea')

    def test_a_connected_board_gives_no_choices(self):
        """Tallyfy can't read another board, so somebody writes the name of its item."""
        column = {'id': 'c1', 'title': 'Order', 'type': 'board_relation', 'settings_str': json.dumps({'boardIds': [7]})}
        result = self.transformer.transform_column(column)
        self.assertEqual((result['type'], result['other_board']), ('text', {'boardIds': [7]}))

    def test_column_value_transformation(self):
        """Test column value transformation."""
        # Test checkbox value
        checkbox_value = {
            'value': json.dumps({'checked': 'true'}),
            'text': 'Checked'
        }
        result = self.transformer.transform_column_value('checkbox', checkbox_value)
        self.assertEqual(result, 'yes')
        
        # Test date value
        date_value = {
            'value': json.dumps({'date': '2024-01-15'}),
            'text': 'Jan 15, 2024'
        }
        result = self.transformer.transform_column_value('date', date_value)
        self.assertEqual(result, '2024-01-15')
        
        # Test numbers value
        number_value = {
            'value': '42',
            'text': '42'
        }
        result = self.transformer.transform_column_value('numbers', number_value)
        self.assertEqual(result, 42.0)


class TestBoardTransformer(unittest.TestCase):
    """Test board transformation."""
    
    def setUp(self):
        self.transformer = BoardTransformer()
    
    def test_basic_board_transformation(self):
        """Test basic board to blueprint transformation."""
        board = {
            'id': '123456',
            'name': 'Product Development',
            'description': 'Track product development tasks',
            'board_kind': 'public',
            'groups': [
                {'id': 'g1', 'title': 'Planning'},
                {'id': 'g2', 'title': 'Development'}
            ],
            'columns': [
                {'id': 'name', 'title': 'Task', 'type': 'name'},
                {'id': 'status', 'title': 'Status', 'type': 'status'}
            ]
        }
        
        result = self.transformer.transform_board_to_blueprint(board)
        
        self.assertEqual(result['name'], 'Product Development')
        self.assertIn('steps', result)
        self.assertTrue(len(result['steps']) > 0)
        self.assertIn('kick_off_form', result)
        self.assertIn('metadata', result)
        self.assertEqual(result['metadata']['original_id'], '123456')
    
    def test_tags_keep_their_names(self):
        board = {'id': 'b1', 'name': 'Sales', 'tags': [{'name': 'urgent'}, {'name': 'late'}]}
        tags = self.transformer.transform_board_to_blueprint(board)['tags']
        self.assertEqual(tags[:2], ['urgent', 'late'])
    
    def test_kanban_view_transformation(self):
        """Test Kanban view paradigm shift."""
        board = {
            'id': '789',
            'name': 'Kanban Board',
            'views': [
                {'type': 'kanban', 'name': 'Kanban View'}
            ],
            'columns': [
                {
                    'id': 'status',
                    'type': 'status',
                    'settings_str': json.dumps({
                        'labels': {
                            '0': 'Backlog',
                            '1': 'In Progress',
                            '2': 'Done'
                        }
                    })
                }
            ],
            'groups': []
        }
        
        result = self.transformer.transform_board_to_blueprint(board)
        
        self.assertIn('KANBAN VIEW TRANSFORMATION', result['description'])
        self.assertEqual(result['metadata']['primary_view'], 'kanban')
    
    def test_timeline_view_transformation(self):
        """Test Timeline view transformation."""
        board = {
            'id': '456',
            'name': 'Project Timeline',
            'views': [
                {'type': 'timeline', 'name': 'Gantt Chart'}
            ],
            'groups': [
                {'id': 'phase1', 'title': 'Phase 1'},
                {'id': 'phase2', 'title': 'Phase 2'}
            ],
            'columns': []
        }
        
        result = self.transformer.transform_board_to_blueprint(board)
        
        self.assertIn('TIMELINE VIEW TRANSFORMATION', result['description'])
        self.assertEqual(result['metadata']['primary_view'], 'timeline')
        
        # Check for phase-based steps. _create_timeline_steps tags each one with the
        # source group it came from, so `group_id`/`is_phase_start` is the metadata
        # contract -- there is no bare `phase` key.
        phase_steps = [s for s in result['steps'] if 'group_id' in s.get('metadata', {})]
        self.assertTrue(len(phase_steps) > 0)
        self.assertTrue(any(s['metadata'].get('is_phase_start') for s in phase_steps))
    
    def test_permission_transformation(self):
        """Test board permission transformation."""
        board = {
            'id': '111',
            'name': 'Private Board',
            'board_kind': 'private',
            'permissions': 'owners',
            'groups': [],
            'columns': []
        }
        
        result = self.transformer.transform_board_to_blueprint(board)
        
        self.assertEqual(result['permissions']['visibility'], 'private')
        self.assertFalse(result['permissions']['can_edit'])
        
        result = self.transformer.transform_board_to_blueprint({**board, 'permissions': 'everyone'})
        self.assertTrue(result['permissions']['can_edit'])
    
    def test_a_board_without_a_description(self):
        """monday gives null for it."""
        board = {'id': '111', 'name': 'Sales', 'description': None, 'permissions': 'everyone', 'groups': [], 'columns': []}
        
        result = self.transformer.transform_board_to_blueprint(board)
        
        self.assertNotIn('None', result['description'])


class TestUserTransformer(unittest.TestCase):
    """Test user transformation."""
    
    def setUp(self):
        self.transformer = UserTransformer()
    
    def test_basic_user_transformation(self):
        """Test basic user transformation."""
        monday_user = {
            'id': 'u123',
            'name': 'John Doe',
            'email': 'john@example.com',
            'kind': 'member',
            'status': 'ACTIVE',
            'title': 'Developer'
        }
        
        result = self.transformer.transform_user(monday_user)
        
        # The member payload carries the email under `text`, as in every vendor.
        self.assertEqual(result['text'], 'john@example.com')
        self.assertEqual(result['firstname'], 'John')
        self.assertEqual(result['lastname'], 'Doe')
        self.assertEqual(result['role'], 'member')
        self.assertTrue(result['active'])
        self.assertEqual(result['title'], 'Developer')
    
    def test_only_an_active_user_is_active(self):
        """Somebody who was deactivated or never accepted the invitation is not."""
        for status in ('INACTIVE', 'PENDING'):
            user = {'id': 'u1', 'name': 'Eve Gone', 'email': 'eve@example.com', 'status': status}
            self.assertFalse(self.transformer.transform_user(user)['active'])
    
    def test_admin_user_transformation(self):
        """Test admin user transformation."""
        admin_user = {
            'id': 'u456',
            'name': 'Admin User',
            'email': 'admin@example.com',
            'kind': 'admin'
        }
        
        result = self.transformer.transform_user(admin_user)
        
        self.assertEqual(result['role'], 'admin')
    
    def test_guest_user_transformation(self):
        """Test guest user transformation."""
        guest_user = {
            'id': 'u789',
            'name': 'Guest User',
            'email': 'guest@example.com',
            'kind': 'guest'
        }
        
        result = self.transformer.transform_user(guest_user)
        
        self.assertEqual(result['role'], 'guest')
    
    def test_team_transformation(self):
        """Test team transformation."""
        # First add some users
        self.transformer.transform_user({
            'id': 'u1',
            'email': 'user1@example.com',
            'name': 'User One'
        })
        self.transformer.transform_user({
            'id': 'u2',
            'email': 'user2@example.com',
            'name': 'User Two'
        })
        
        monday_team = {
            'id': 't123',
            'name': 'Engineering Team',
            'users': [
                {'id': 'u1'},
                {'id': 'u2'}
            ],
            'owners': [
                {'id': 'u1'}
            ]
        }
        
        result = self.transformer.transform_team(monday_team)
        
        self.assertEqual(result['name'], 'Engineering Team')
        self.assertEqual(len(result['members']), 2)
        self.assertEqual(len(result['admins']), 1)
        self.assertIn('user1@example.com', result['members'])
    
    def test_user_without_email(self):
        """A person without an address is handed on, so that the report names them."""
        user_no_email = {
            'id': 'u999',
            'name': 'No Email User'
        }
        
        result = self.transformer.transform_user(user_no_email)
        
        self.assertEqual((result['text'], result['firstname']), ('', 'No'))


class TestInstanceTransformer(unittest.TestCase):
    """Test instance/item transformation."""
    
    def setUp(self):
        self.transformer = InstanceTransformer()
    
    def test_basic_item_transformation(self):
        """Test basic item to process transformation."""
        item = {
            'id': 'item123',
            'name': 'Complete Documentation',
            'state': 'active',
            'group': {'id': 'g1', 'title': 'Q1 Tasks'},
            'column_values': [
                {
                    'id': 'status',
                    'type': 'status',
                    'text': 'In Progress',
                    'value': json.dumps({'label': 'In Progress'})
                }
            ],
            'created_at': '2024-01-01T10:00:00Z',
            'updated_at': '2024-01-15T15:00:00Z'
        }
        
        result = self.transformer.transform_item_to_process(
            item, 
            'blueprint123',
            {'u1': 'tallyfy_user1'}
        )
        
        self.assertEqual(result['name'], 'Complete Documentation')
        # The API entity is `checklist`; `blueprint` is only the UI name for it.
        self.assertEqual(result['checklist_id'], 'blueprint123')
        self.assertEqual(result['status'], 'active')
        self.assertIn('data', result)
        self.assertEqual(result['metadata']['original_id'], 'item123')
    
    def test_item_with_assignees(self):
        """Test item with people column transformation."""
        item = {
            'id': 'item456',
            'name': 'Task with Assignees',
            'column_values': [
                {
                    'id': 'people',
                    'type': 'people',
                    'value': json.dumps({
                        'personsAndTeams': [
                            {'id': 'u1'},
                            {'id': 'u2'}
                        ]
                    })
                }
            ]
        }
        
        user_mapping = {
            'u1': 'tallyfy_user1',
            'u2': 'tallyfy_user2'
        }
        
        result = self.transformer.transform_item_to_process(
            item,
            'blueprint123',
            user_mapping
        )
        
        self.assertEqual(len(result['assignees']), 2)
        self.assertIn('tallyfy_user1', result['assignees'])
        self.assertIn('tallyfy_user2', result['assignees'])
    
    def test_item_with_subitems(self):
        """Test item with subitems transformation."""
        item = {
            'id': 'item789',
            'name': 'Task with Subitems',
            'subitems': [
                {
                    'id': 'sub1',
                    'name': 'Subtask 1',
                    'column_values': [
                        {
                            'type': 'status',
                            'text': 'Done'
                        }
                    ]
                },
                {
                    'id': 'sub2',
                    'name': 'Subtask 2',
                    'column_values': []
                }
            ]
        }
        
        result = self.transformer.transform_item_to_process(
            item,
            'blueprint123',
            {}
        )
        
        self.assertIn('checklists', result)
        self.assertEqual(len(result['checklists']), 2)
        self.assertTrue(result['checklists'][0]['checked'])  # Done status
        self.assertFalse(result['checklists'][1]['checked'])  # No status
    
    def test_updates_transformation(self):
        """Test item updates to comments transformation."""
        updates = [
            {
                'id': 'update1',
                'body': 'This is a comment',
                'created_at': '2024-01-10T12:00:00Z',
                'creator': {
                    'id': 'u1',
                    'name': 'John Doe'
                }
            }
        ]
        
        user_mapping = {'u1': 'tallyfy_user1'}
        
        result = self.transformer.transform_updates(updates, user_mapping)
        
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['text'], 'This is a comment')
        self.assertEqual(result[0]['author'], 'tallyfy_user1')
    
    def test_migration_report_generation(self):
        """Test migration report generation."""
        items = [
            {
                'id': '1',
                'name': 'Item 1',
                'state': 'active',
                'group': {'title': 'Group A'},
                'column_values': [
                    {'type': 'text'},
                    {'type': 'status'}
                ]
            },
            {
                'id': '2',
                'name': 'Item 2',
                'state': 'archived',
                'group': {'title': 'Group B'},
                'subitems': [{'id': 's1'}],
                'assets': [{'id': 'f1'}]
            }
        ]
        
        report = self.transformer.create_migration_report(items)
        
        self.assertEqual(report['total_items'], 2)
        self.assertEqual(report['state_distribution']['active'], 1)
        self.assertEqual(report['state_distribution']['archived'], 1)
        self.assertEqual(report['items_with_subitems'], 1)
        self.assertEqual(report['items_with_files'], 1)
        self.assertIn('Group A', report['groups'])
        self.assertIn('text', report['column_types_used'])


def run_tests():
    """Run all tests."""
    unittest.main()


if __name__ == '__main__':
    run_tests()

class TestUserValidation(unittest.TestCase):
    """Regression: the phone check was pointed at the email key."""

    def setUp(self):
        self.validator = Validator()

    def test_a_valid_email_does_not_warn_about_a_phone_number(self):
        """`text` is the Tallyfy EMAIL key.

        The phone check ran PHONE_PATTERN against `text`, which the check above
        it had already validated as an email, so every Monday user was warned
        that their email address was an invalid phone number.
        """
        result = self.validator.validate_user({
            'text': 'jane@example.com',
            'firstname': 'Jane',
            'lastname': 'Doe',
        })

        phone_warnings = [
            w for w in result.get('warnings', []) if 'Phone number' in w
        ]
        self.assertEqual(phone_warnings, [])

    def test_a_bad_phone_still_warns(self):
        result = self.validator.validate_user({
            'text': 'jane@example.com',
            'firstname': 'Jane',
            'lastname': 'Doe',
            'phone': 'not-a-phone',
        })

        self.assertTrue(
            any('Phone number' in w for w in result.get('warnings', [])),
            'a genuinely invalid phone number must still be reported'
        )
