"""A person who is already a Tallyfy member keeps that account. A missing person gets none."""

import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.main import PipefyMigrationOrchestrator
from shared.missing_members import MissingMembers


def tallyfy(path, body):
    """Answers a search for members. Ada is the only one."""
    return {'data': [{'id': '41'}] if body['filter']['value'].lower() == 'ada@example.com' else []}


@pytest.mark.parametrize('dry_run, mapped', [(False, [('p1', '41', 'user')]), (True, [])])
def test_only_a_member_is_mapped(dry_run, mapped):
    migration = object.__new__(PipefyMigrationOrchestrator)
    migration.missing_members = MissingMembers(tallyfy)
    migration.pipefy_client = MagicMock()
    migration.pipefy_client.list_users.return_value = [
        {'id': 'p1', 'name': 'Ada Old', 'email': 'ada@example.com', 'role': 'member'},
        {'id': 'p2', 'name': 'Bo New', 'email': 'bo@example.com', 'role': 'member'},
    ]
    migration.id_mapper = MagicMock()
    migration.progress = MagicMock()
    migration.progress.track.side_effect = lambda people, description: people

    migration._phase_users(dry_run=dry_run)

    assert [c.args for c in migration.id_mapper.add_mapping.call_args_list] == mapped
    assert [person['name'] for person in migration.missing_members.missing] == ['Bo New']


def test_a_card_keeps_only_the_assignees_who_are_members():
    migration = object.__new__(PipefyMigrationOrchestrator)
    migration.id_mapper = MagicMock()
    migration.id_mapper.get_tallyfy_id.side_effect = lambda source_id, kind: {'p1': '41'}.get(source_id)

    process = migration._transform_card_to_process({'assignees': [{'id': 'p1'}, {'id': 'p2'}]}, 'c1')

    assert process['assignees'] == ['41']
