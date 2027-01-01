"""
Read Tallyfy's lists, counts and members.

``POST /organizations/{org}/{list}/query`` answers one page of at most 100 rows,
as ``{"data": [...], "meta": {...}}``. ``send`` is the client's own way to post:
it takes the path inside the organization and the body, and returns the answer.
"""

from typing import Any, Callable, Dict, List, Optional

import requests

Send = Callable[[str, Dict[str, Any]], Dict[str, Any]]

ROWS_PER_PAGE = 100


def all_rows(send: Send, list_name: str, columns: List[str]) -> List[Dict[str, Any]]:
    """Every row of a list, with its id and the given columns."""
    body = {'v': 1, 'columns': columns, 'page_size': ROWS_PER_PAGE}
    rows: List[Dict[str, Any]] = []
    while True:
        answer = send(f'/{list_name}/query', body)
        rows.extend(answer['data'])
        if not answer['meta']['hasMore']:
            return rows
        body = {**body, 'cursor': answer['meta']['nextCursor']}


def row_count(send: Send, list_name: str, column: str) -> int:
    """How many rows a list has. ``column`` is any column of that list."""
    body = {'v': 1, 'columns': [column], 'page_size': 1, 'count': 'exact'}
    return send(f'/{list_name}/query', body)['meta']['count']


def member_by_email(send: Send, email: Optional[str]) -> Optional[Dict[str, Any]]:
    """The member with this address, or None. The API ignores upper and lower case."""
    if not email:
        return None
    rows = send('/users/query', {
        'v': 1,
        'columns': ['name', 'email'],
        'filter': {'column': 'email', 'operator': 'eq', 'value': email},
        'page_size': 1,
    })['data']
    return rows[0] if rows else None


def refusal_reason(error: requests.RequestException) -> str:
    """What the API said, or the error itself when it gave no answer."""
    try:
        answer = error.response.json()
        errors = [text for texts in answer.get('errors', {}).values() for text in texts]
        return ' '.join(errors) or answer['message']
    except (AttributeError, KeyError, ValueError):
        return str(error)
