"""
The people of the source system who are not in Tallyfy.

A migration doesn't create members. It lists the missing people with address and
role, and an administrator invites them. Only with --invite-missing-members does
it invite them itself, and then each of them gets an email.
"""

import argparse
import logging
import os
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

from shared.tallyfy_queries import Send, member_by_email

logger = logging.getLogger(__name__)

# The roles of a member in Tallyfy, each with the names that source systems use for it.
# Only the administrator of a whole account becomes an admin. Somebody who owns or
# manages one workspace, board or process does not.
ROLES = {
    'admin': ('admin', 'administrator', 'super_admin', 'account_owner'),
    'standard': (
        'member', 'standard', 'normal', 'regular', 'user', 'full', 'power', 'contributor', 'custom', 'developer',
        'owner', 'manager', 'project_manager', 'team_lead',
        'workspace_admin', 'process_admin', 'board_admin', 'app_admin',
    ),
    'light': (
        'light', 'light_user', 'guest', 'anonymous_guest', 'viewer', 'view_only', 'readonly', 'external', 'respondent',
    ),
}

INVITE_MESSAGE = 'Our work is moving to Tallyfy. Please accept this invitation to join us there.'


def add_invite_switch(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        '--invite-missing-members',
        action='store_true',
        help='Invite the people who are not in Tallyfy yet. Each of them gets an email. '
             'Without this switch they are only listed in the report.',
    )


def dry_run_is_set() -> bool:
    """Whether DRY_RUN in the environment asks for a dry run.

    An email can't be taken back, so 1 and yes count as well as true.
    """
    return os.getenv('DRY_RUN', '').strip().lower() in ('true', '1', 'yes')


class MissingMembers:
    """Finds the members a migration needs, and keeps a list of the people who are missing."""

    def __init__(self, send: Send, invite: bool = False, dry_run: bool = False):
        self._send = send
        self._invite = invite
        # Also in a migrator that only knows --dry-run.
        self._dry_run = dry_run or dry_run_is_set()
        self._team: Set[str] = set()
        self.missing: List[Dict[str, str]] = []
        self.invited: List[Dict[str, str]] = []

    def member_id(self, email: Optional[str], first_name: Optional[str], last_name: Optional[str],
                  role: Optional[str], active: bool = True, unread: bool = False) -> Optional[str]:
        """The id of the member with this address, or None when the person is missing.

        The role is the one of the source system, under its own name. Somebody is unread
        when the source system gave only the name and refused the rest.
        """
        email = (email or '').strip()
        member = member_by_email(self._send, email)
        seen_before = self.knows(email)
        self._team.add(email.lower())
        if member:
            return member['id']
        if seen_before:
            return None

        notes = []
        tallyfy_role = _tallyfy_role(role)
        if not tallyfy_role:
            tallyfy_role = 'light'
            notes.append('Tallyfy has no such role for a member, so this person gets the lowest one.')
        if unread:
            notes.append('The details of this person could not be read, so the address and the role are not known.')
        if not role and not unread:
            notes.append('The source system gives no role for this person.')
        if not email and not unread:
            notes.append('The source system has no email address for this person.')
        if not active:
            notes.append('This person is not active in the source system.')

        invited_id = None
        if self._invite and email and active and self._dry_run:
            notes.append('Not invited, because this is a dry run.')
        elif self._invite and email and active:
            try:
                invited_id = self._invite_person(email, first_name, last_name, tallyfy_role)
            except requests.RequestException as error:
                notes.append(f'The invitation failed: {_reason(error)}')

        person = {
            'name': f'{first_name or ""} {last_name or ""}'.strip(),
            'email': email,
            'source_role': role or '',
            'role': tallyfy_role,
            'note': ' '.join(notes),
        }
        if invited_id:
            self.invited.append(person)
            logger.info('Invited to Tallyfy: %(name)s, %(email)s, %(role)s.', person)
        else:
            self.missing.append(person)
            logger.warning('Not in Tallyfy: %(name)s, %(email)s, %(role)s. %(note)s', person)
        return invited_id

    def knows(self, email: str) -> bool:
        """Whether this is the address of somebody in the team, in Tallyfy or not."""
        return bool(email.strip()) and email.strip().lower() in self._team

    def report(self) -> Dict[str, List[Dict[str, str]]]:
        """The part of a migration report that names the missing and the invited people."""
        return {'missing_members': self.missing, 'invited_members': self.invited}

    def _invite_person(self, email: str, first_name: Optional[str], last_name: Optional[str], role: str) -> str:
        try:
            answer = self._send('/users/invite', {
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'role': role,
                'message': INVITE_MESSAGE,
            })
            return str(answer['data']['id'])
        except requests.RequestException:
            # A client may send a request again when the answer was lost. The second
            # one is refused, although the person was invited by the first.
            member = member_by_email(self._send, email)
            if not member:
                raise
            return member['id']


def one_per_person(memberships: List[Dict[str, Any]], id_field: str, role_field: str) -> List[Dict[str, Any]]:
    """Gives somebody who is in several groups once, with the best of the memberships.

    That is one with an address, then an active one, then the one with the highest role.
    """
    def rank(membership: Dict[str, Any]) -> Tuple[bool, bool, bool, int]:
        role = membership.get(role_field)
        return (
            not membership.get('email'),
            (membership.get('status') or 'active') != 'active',
            not role,
            [*ROLES, None].index(_tallyfy_role(role)),
        )

    people: Dict[Any, Dict[str, Any]] = {}
    for membership in sorted(memberships, key=rank):
        people.setdefault(membership.get(id_field) or object(), membership)
    return list(people.values())


def _tallyfy_role(role: Optional[str]) -> Optional[str]:
    """The role in Tallyfy for a role of the source system, or None when it has no match."""
    name = (role or 'member').lower().replace(' ', '_')
    return next((tallyfy_role for tallyfy_role, names in ROLES.items() if name in names), None)


def _reason(error: requests.RequestException) -> str:
    """What the API said, or the error itself when it gave no answer."""
    try:
        answer = error.response.json()
        errors = [text for texts in answer.get('errors', {}).values() for text in texts]
        return ' '.join(errors) or answer['message']
    except (AttributeError, KeyError, ValueError):
        return str(error)
