"""A person who is already a Tallyfy member keeps that account. A missing person gets none."""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import AsanaMigrationOrchestrator
from src.transformers.user_transformer import UserTransformer
from shared.missing_members import MissingMembers


def tallyfy(path, body):
    """Answers a search for members. Ada is the only one."""
    return {'data': [{'id': '41'}] if body['filter']['value'].lower() == 'ada@example.com' else []}


def test_only_a_member_is_mapped():
    migration = object.__new__(AsanaMigrationOrchestrator)
    migration.workspace_gid = 'w1'
    migration.target_counts = {}
    migration.user_transformer = UserTransformer()
    for part in ('asana_client', 'tallyfy_client', 'checkpoint_manager', 'progress_tracker', 'validator', 'id_mapper'):
        setattr(migration, part, MagicMock())
    migration.checkpoint_manager.get_processed_items.return_value = []
    migration.asana_client.get_users.return_value = [
        {'gid': '1', 'name': 'Ada Old', 'email': 'ada@example.com'},
        {'gid': '2', 'name': 'Bo New', 'email': 'bo@example.com'},
    ]
    migration.missing_members = MissingMembers(tallyfy)

    results = migration.migrate_users()

    assert results['errors'] == []
    mapped = [(c.kwargs['asana_gid'], c.kwargs['tallyfy_id']) for c in migration.id_mapper.add_user_mapping.call_args_list]
    assert mapped == [('1', '41')]
    assert [person['name'] for person in migration.missing_members.missing] == ['Bo New']
