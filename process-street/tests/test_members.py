"""A person who is already a Tallyfy member keeps that account. A missing person gets none."""

import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import MigrationOrchestrator
from src.transformers.user_transformer import UserTransformer
from shared.missing_members import MissingMembers


def tallyfy(path, body):
    """Answers a search for members. Ada is the only one."""
    return {'data': [{'id': '41'}] if body['filter']['value'].lower() == 'ada@example.com' else []}


@pytest.mark.parametrize('dry_run, mapped', [(False, [('p1', '41', 'user')]), (True, [])])
def test_only_a_member_is_mapped(dry_run, mapped):
    migration = object.__new__(MigrationOrchestrator)
    migration.missing_members = MissingMembers(tallyfy)
    migration.ps_client = MagicMock()
    migration.ps_client.list_users.return_value = [
        {'id': 'p1', 'firstName': 'Ada', 'lastName': 'Old', 'email': 'ada@example.com'},
        {'id': 'p2', 'firstName': 'Bo', 'lastName': 'New', 'email': 'bo@example.com'},
    ]
    migration.id_mapper = MagicMock()
    migration.user_transformer = UserTransformer(migration.id_mapper)
    migration.progress = MagicMock()
    migration.progress.track.side_effect = lambda people, description: people

    migration._phase_users(dry_run=dry_run)

    assert [c.args for c in migration.id_mapper.add_mapping.call_args_list] == mapped
    assert [person['name'] for person in migration.missing_members.missing] == ['Bo New']
