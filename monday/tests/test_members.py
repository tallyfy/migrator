"""A person who is already a Tallyfy member keeps that account."""

from unittest.mock import MagicMock

import pytest

from src.main import MondayMigrator
from src.transformers.user_transformer import UserTransformer

USERS = [
    {'id': 'm1', 'name': 'Ada Old', 'email': 'Ada@example.com', 'enabled': True},
    {'id': 'm2', 'name': 'Bo New', 'email': 'bo@example.com', 'enabled': True},
]


@pytest.fixture
def migration():
    migration = object.__new__(MondayMigrator)
    migration.dry_run = False
    migration.user_transformer = UserTransformer()
    for part in ('tallyfy', 'id_mapper', 'progress', 'error_handler', '_save_checkpoint'):
        setattr(migration, part, MagicMock())
    migration.tallyfy.get_member_by_email.side_effect = {'ada@example.com': {'id': '41'}}.get
    migration.tallyfy.create_member.return_value = {'id': '42'}
    return migration


def test_only_a_person_without_an_account_is_created(migration):
    results = migration._phase_users(USERS, [])

    assert results == {'users_created': 1, 'users_skipped': 1, 'teams_created': 0, 'errors': []}
    assert [c.args for c in migration.id_mapper.add_mapping.call_args_list] == [('user', 'm1', '41'), ('user', 'm2', '42')]
    assert [c.kwargs['email'] for c in migration.tallyfy.create_member.call_args_list] == ['bo@example.com']


def test_a_dry_run_asks_tallyfy_nothing(migration):
    migration.dry_run = True

    assert migration._phase_users(USERS, [])['users_created'] == 2
    assert migration.tallyfy.mock_calls == []
