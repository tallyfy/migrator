"""A person who is already a Tallyfy member keeps that account."""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import KissflowMigrator
from src.transformers.user_transformer import UserTransformer


def test_only_a_person_without_an_account_is_created():
    migration = object.__new__(KissflowMigrator)
    migration.dry_run = False
    migration.stats = {'users': {'total': 2, 'migrated': 0, 'failed': 0}}
    migration.user_transformer = UserTransformer()
    for part in ('tallyfy_client', 'id_mapper', 'error_handler'):
        setattr(migration, part, MagicMock())
    migration.id_mapper.get_tallyfy_id.return_value = None
    migration.tallyfy_client.get_member_by_email.side_effect = {'ada@example.com': {'id': '41'}}.get
    migration.tallyfy_client.create_member.return_value = {'id': '42'}

    mapping = migration._migrate_users([
        {'Id': 'k1', 'Name': 'Ada Old', 'Email': 'ada@example.com'},
        {'Id': 'k2', 'Name': 'Bo New', 'Email': 'bo@example.com'},
    ])

    assert mapping == {'k1': '41', 'k2': '42'}
    assert [c.kwargs['email'] for c in migration.tallyfy_client.create_member.call_args_list] == ['bo@example.com']
