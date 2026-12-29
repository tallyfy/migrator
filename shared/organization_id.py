"""The id of the Tallyfy organization a migration writes to."""

import re
from typing import Optional


def require_organization_id(value: Optional[str], setting: str = 'TALLYFY_ORGANIZATION') -> str:
    """Return the id as given, or stop with a message that says where to find it."""
    if not re.fullmatch(r'[0-9a-f]{32}', value or ''):
        raise ValueError(
            f'{setting} must be the id of your Tallyfy organization, 32 characters of '
            f'0-9 and a-f. It is {value!r} now. The id is in Tallyfy under '
            f'Settings > Organization > Details.'
        )
    return value
