"""A person who is already a Tallyfy member keeps that account."""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import AsanaMigrationOrchestrator
from src.transformers.user_transformer import UserTransformer


def test_only_a_person_without_an_account_is_created():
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
    migration.tallyfy_client.get_member_by_email.side_effect = {'ada@example.com': {'id': '41'}}.get
    migration.tallyfy_client.create_member.return_value = {'id': '42'}

    results = migration.migrate_users()

    assert results['errors'] == []
    assert [c.kwargs['email'] for c in migration.tallyfy_client.create_member.call_args_list] == ['bo@example.com']
    mapped = [(c.kwargs['asana_gid'], c.kwargs['tallyfy_id']) for c in migration.id_mapper.add_user_mapping.call_args_list]
    assert mapped == [('1', '41'), ('2', '42')]
