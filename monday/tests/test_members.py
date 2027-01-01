"""A person who is already a Tallyfy member keeps that account. A missing person gets none."""

from unittest.mock import MagicMock

import pytest

from src.main import MondayMigrator
from src.transformers.user_transformer import UserTransformer
from shared.missing_members import MissingMembers


def tallyfy(path, body):
    """Answers a search for members. Ada is the only one."""
    return {'data': [{'id': '41'}] if body['filter']['value'].lower() == 'ada@example.com' else []}


@pytest.mark.parametrize('dry_run, mapped', [(False, [('user', 'm1', '41')]), (True, [])])
def test_only_a_member_is_mapped(dry_run, mapped):
    migration = object.__new__(MondayMigrator)
    migration.dry_run = dry_run
    migration.user_transformer = UserTransformer()
    migration.missing_members = MissingMembers(tallyfy)
    for part in ('tallyfy', 'id_mapper', 'progress', 'error_handler', '_save_checkpoint'):
        setattr(migration, part, MagicMock())

    results = migration._phase_users([
        {'id': 'm1', 'name': 'Ada Old', 'email': 'Ada@example.com', 'kind': 'member', 'status': 'ACTIVE'},
        {'id': 'm2', 'name': 'Bo New', 'email': 'bo@example.com', 'kind': 'member', 'status': 'ACTIVE'},
    ], [])

    assert results == {'users_matched': 1, 'teams_created': 0, 'errors': []}
    assert [c.args for c in migration.id_mapper.add_mapping.call_args_list] == mapped
    assert [person['name'] for person in migration.missing_members.missing] == ['Bo New']
