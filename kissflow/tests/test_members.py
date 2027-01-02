"""A person who is already a Tallyfy member keeps that account. A missing person gets none."""

import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import KissflowMigrator
from src.transformers.user_transformer import UserTransformer
from shared.missing_members import MissingMembers


def tallyfy(path, body):
    """Answers a search for members. Ada is the only one."""
    return {'data': [{'id': '41'}] if body['filter']['value'].lower() == 'ada@example.com' else []}


@pytest.mark.parametrize('dry_run, stored', [(False, [('user', 'k1', '41')]), (True, [])])
def test_only_a_member_is_mapped(dry_run, stored):
    migration = object.__new__(KissflowMigrator)
    migration.dry_run = dry_run
    migration.stats = {'users': {'total': 2, 'migrated': 0, 'failed': 0}}
    migration.user_transformer = UserTransformer()
    for part in ('tallyfy_client', 'id_mapper', 'error_handler'):
        setattr(migration, part, MagicMock())
    migration.id_mapper.get_tallyfy_id.return_value = None
    migration.missing_members = MissingMembers(tallyfy)

    mapping = migration._migrate_users([
        {'Id': 'k1', 'FirstName': 'Ada', 'LastName': 'Old', 'Email': 'ada@example.com'},
        {'Id': 'k2', 'FirstName': 'Bo', 'LastName': 'New', 'Email': 'bo@example.com'},
    ])

    assert mapping == {'k1': '41'}
    assert [c.args for c in migration.id_mapper.add_mapping.call_args_list] == stored
    assert [person['name'] for person in migration.missing_members.missing] == ['Bo New']
