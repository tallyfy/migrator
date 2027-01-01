"""
The people of the source system who are not in Tallyfy.

A migration doesn't create members. It lists the missing people with address and
role, and an administrator invites them. Only with --invite-missing-members does
it invite them itself, and then each of them gets an email.
"""

import argparse
import logging
from typing import Dict, List, Optional

import requests

from shared.tallyfy_queries import Send, member_by_email

logger = logging.getLogger(__name__)

# What a migrator calls a role, and the name of that role in Tallyfy.
ROLES = {
    'owner': 'admin',
    'admin': 'admin',
    'member': 'standard',
    'standard': 'standard',
    'normal': 'standard',
    'light': 'light',
    'guest': 'light',
}
LOWEST_ROLE = 'light'

INVITE_MESSAGE = 'Our work is moving to Tallyfy. Please accept this invitation to join us there.'


def add_invite_switch(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        '--invite-missing-members',
        action='store_true',
        help='Invite the people who are not in Tallyfy yet. Each of them gets an email. '
             'Without this switch they are only listed in the report.',
    )


class MissingMembers:
    """Finds the members a migration needs, and keeps a list of the people who are missing."""

    def __init__(self, send: Send, invite: bool = False):
        self._send = send
        self._invite = invite
        self.missing: List[Dict[str, str]] = []
        self.invited: List[Dict[str, str]] = []

    def member_id(self, email: Optional[str], first_name: Optional[str], last_name: Optional[str],
                  role: Optional[str], active: bool = True) -> Optional[str]:
        """The id of the member with this address, or None when the person is missing."""
        member = member_by_email(self._send, email)
        if member:
            return member['id']
        if self.is_missing(email):
            return None

        notes = []
        tallyfy_role = ROLES.get((role or '').lower())
        if not tallyfy_role:
            tallyfy_role = LOWEST_ROLE
            notes.append(f'Tallyfy has no role {role!r} for a member, so this is the lowest one.')
        if not email:
            notes.append('The source system has no email address for this person.')
        if not active:
            notes.append('This person is not active in the source system.')

        invited_id = None
        if self._invite and email and active:
            try:
                invited_id = self._invite_person(email, first_name, last_name, tallyfy_role)
            except requests.RequestException as error:
                notes.append(f'The invitation failed: {_reason(error)}')

        person = {
            'name': f'{first_name or ""} {last_name or ""}'.strip(),
            'email': email or '',
            'role': tallyfy_role,
            'note': ' '.join(notes),
        }
        if invited_id:
            self.invited.append(person)
        else:
            self.missing.append(person)
            logger.warning('Not in Tallyfy: %(name)s, %(email)s, %(role)s. %(note)s', person)
        return invited_id

    def is_missing(self, email: Optional[str]) -> bool:
        return bool(email) and email.lower() in [person['email'].lower() for person in self.missing]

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


def _reason(error: requests.RequestException) -> str:
    """What the API said, or the error itself when it gave no answer."""
    try:
        answer = error.response.json()
        errors = [text for texts in answer.get('errors', {}).values() for text in texts]
        return ' '.join(errors) or answer['message']
    except (AttributeError, KeyError, ValueError):
        return str(error)
