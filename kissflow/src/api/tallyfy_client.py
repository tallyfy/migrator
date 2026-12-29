"""Tallyfy API client for Kissflow migration."""

import os
import sys

import requests
import logging
from typing import Dict, List, Optional, Any

# The repo root holds the shared package. This module is imported both via
# `main.py` (which bootstraps the path itself) and directly by tests, so it
# cannot rely on a caller having done it.
import os as _os, sys as _sys
_sys.path.insert(
    0,
    _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))),
)
from shared.capture_shapes import normalize_captures
from shared.tallyfy_queries import member_by_email

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Vendor entry points run as scripts, so only the vendor root is on sys.path and
# `import shared` would fail. Prepend the repo root so the shared encoder and the
# kick-off field cache are genuinely importable.
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from shared.kickoff_fields import KickoffFieldCache
from shared.prerun_encoder import build_prerun_payload

logger = logging.getLogger(__name__)


class TallyfyClient:
    """Client for interacting with Tallyfy API."""
    
    # CORRECT Tallyfy field types from api-v2
    FIELD_TYPES = {
        'text',          # Short text (max 255 chars)
        'textarea',      # Long text (max 6000 chars)
        'radio',         # Radio buttons
        'dropdown',      # Single select dropdown
        'multiselect',   # Multiple select
        'date',          # Date picker
        'email',         # Email field
        'file',          # File upload
        'table',         # Table/grid
        'assignees_form' # User/guest assignment
    }
    
    def __init__(self, api_token: str, organization_id: str,
                 base_url: str = "https://go.tallyfy.com/api"):
        """Initialize Tallyfy client.
        
        Args:
            api_token: Tallyfy API token
            organization_id: Organization ID
            base_url: API base URL
        """
        self.api_token = api_token
        self.organization_id = organization_id
        self.base_url = base_url.rstrip('/')
        self.session = self._create_session()

        # Kick-off field definitions per template, fetched once and reused, so
        # launch payloads can be keyed by timeline_id.
        self._kickoff_field_cache = KickoffFieldCache(self)
        
    def _create_session(self) -> requests.Session:
        """Create HTTP session with retry strategy."""
        session = requests.Session()
        
        # Configure retries
        retry_strategy = Retry(
            total=5,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        # A member query only reads, so its POST may be sent again as well.
        session.mount(
            self._url('/users/query'),
            HTTPAdapter(max_retries=retry_strategy.new(allowed_methods=None)),
        )
        
        # Set headers
        session.headers.update({
            'Authorization': f'Bearer {self.api_token}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-Tallyfy-Client': 'APIClient',
        })
        
        return session
    
    def _url(self, path: str) -> str:
        """Address of a path inside the organization."""
        return f"{self.base_url}/organizations/{self.organization_id}{path}"

    def _query(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """Send a query for the helpers in shared/tallyfy_queries.py."""
        response = self.session.post(self._url(path), json=body)
        response.raise_for_status()
        return response.json()
    
    def test_connection(self) -> Dict[str, Any]:
        """Test API connectivity.
        
        Returns:
            Organization info if successful
        """
        response = self.session.get(f"{self.base_url}/organizations/{self.organization_id}")
        response.raise_for_status()
        return response.json()
    
    def create_member(self, email: str, first_name: str, last_name: str,
                     role: str = 'member') -> Dict[str, Any]:
        """Create a new member.
        
        Args:
            email: User email
            first_name: First name
            last_name: Last name
            role: Member role (admin, member, light)
            
        Returns:
            Created member object
        """
        data = {
            "email": email,
            'firstname': first_name,
            'lastname': last_name,
            'role': role,
            'organization_id': self.organization_id
        }
        response = self.session.post(f"{self.base_url}/members", json=data)
        
        if response.status_code == 409:
            # User already exists
            logger.info(f"Member {email} already exists")
            return self.get_member_by_email(email)
            
        response.raise_for_status()
        return response.json()
    
    def get_member_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Get member by email.
        
        Args:
            email: User email
            
        Returns:
            Member object or None
        """
        return member_by_email(self._query, email)
    
    def create_group(self, name: str, member_ids: List[str]) -> Dict[str, Any]:
        """Create a group.
        
        Args:
            name: Group name
            member_ids: List of member IDs
            
        Returns:
            Created group object
        """
        data = {
            'name': name,
            'members': member_ids,
            'organization_id': self.organization_id
        }
        response = self.session.post(f"{self.base_url}/groups", json=data)
        response.raise_for_status()
        return response.json()
    

    @staticmethod
    def build_prerun_fields(captures):
        """
        Normalise kick-off fields for a checklist's ``prerun`` array.

        api-v2 serves no ``preruns`` store route: kick-off fields are sent as a
        ``prerun`` array on the checklist itself. Each entry obeys the same
        capture rules as a step field.
        """
        return normalize_captures(captures)

    def create_blueprint(self, name: str, description: str = '',
                        steps: List[Dict] = None,
                        prerun: List[Dict] = None) -> Dict[str, Any]:
        """Create a blueprint (template).
        
        Args:
            name: Blueprint name
            description: Blueprint description
            steps: List of step definitions
            
        Returns:
            Created blueprint object
        """
        data = {
            'name': name,
            'description': description,
            'organization_id': self.organization_id,
            'steps': steps or []
        }

        # Kick-off fields ride a `prerun` array on this create body. There is
        # no route to add them afterwards, so if they are not here they are
        # never created -- and every kick-off value then has nothing to key
        # against at launch. The wire key is `prerun`, not `kick_off_form`.
        if prerun:
            data['prerun'] = self.build_prerun_fields(prerun)
        response = self.session.post(f"{self.base_url}/organizations/{self.organization_id}/checklists", json=data)
        response.raise_for_status()
        return response.json()

    def get_checklist(self, checklist_id: str) -> Dict[str, Any]:
        """Get a blueprint (template), including its kick-off field definitions.

        The response carries the template's kick-off fields as an inlined
        `prerun` array, where each entry's `id` is the `timeline_id` that the
        launch payload must be keyed by. Without this the migration cannot know
        a timeline_id, and the API discards every kick-off value it sends.

        Args:
            checklist_id: Blueprint ID

        Returns:
            Checklist object
        """
        # NOTE: base_url already ends in `/api` (see the constructor default), so
        # the path continues at `/organizations` -- matching test_connection.
        # `create_blueprint` and `create_process` in this same client build
        # `{base_url}/api/organizations/...`, which double-prefixes to
        # `/api/api/organizations/...`. That is a PRE-EXISTING defect on those
        # two methods, left unchanged here because correcting a live launch
        # endpoint is outside this fix and needs verification against the API.
        response = self.session.get(
            f"{self.base_url}/organizations/{self.organization_id}/checklists/{checklist_id}"
        )
        response.raise_for_status()
        return response.json()

    def create_process(self, checklist_id: str, name: str,
                      data: Optional[Dict] = None) -> Dict[str, Any]:
        """Create a process (running instance).
        
        Args:
            checklist_id: Blueprint ID to instantiate
            name: Process name
            data: Kick-off form data
            
        Returns:
            Created process object
        """
        payload = {
            'checklist_id': checklist_id,
            'name': name,
            'organization_id': self.organization_id
        }
        # The API request key is `prerun`. A body sent as `prerun_data` is
        # silently discarded by the API, losing every kick-off value, and any
        # required kick-off field then fails the launch with a 422. The value
        # must be an object keyed by each field's timeline_id, never a list.
        #
        # Resolution happens HERE rather than in the transformer because this is
        # the single choke point every Kissflow launch passes through (process
        # instances, board cards and app records all land here). An optional
        # `kickoff_fields` argument on the transformer would just be another
        # parameter nobody passes -- which is exactly how this data was being
        # discarded unnoticed.
        if data:
            payload['prerun'] = self._resolve_prerun(checklist_id, data)

        response = self.session.post(f"{self.base_url}/organizations/{self.organization_id}/runs", json=payload)
        response.raise_for_status()
        return response.json()

    def _resolve_prerun(self, checklist_id: str, data: Any) -> Dict[str, Any]:
        """
        Key kick-off values by the target template's timeline_ids.

        Kissflow keys its values by field NAME, which is the identifier shared
        with the Tallyfy kick-off field's label; the encoder resolves those to
        timeline_ids and encodes each value for its field type.
        """
        kickoff_fields = self._kickoff_field_cache.require(checklist_id)
        return build_prerun_payload(data, kickoff_fields, strict=True)
    
    def update_task(self, task_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Update a task.
        
        Args:
            task_id: Task ID
            data: Update data
            
        Returns:
            Updated task object
        """
        response = self.session.put(f"{self.base_url}/tasks/{task_id}", json=data)
        response.raise_for_status()
        return response.json()
    
    def add_comment(self, task_id: str, text: str) -> Dict[str, Any]:
        """Add comment to task.
        
        Args:
            task_id: Task ID
            text: Comment text
            
        Returns:
            Created comment object
        """
        data = {
            'task_id': task_id,
            "text": text
        }
        response = self.session.post(f"{self.base_url}/comments", json=data)
        response.raise_for_status()
        return response.json()
    
    def upload_file(self, task_id: str, file_path: str) -> Dict[str, Any]:
        """Upload file to task.
        
        Args:
            task_id: Task ID
            file_path: Path to file
            
        Returns:
            Upload result
        """
        with open(file_path, 'rb') as f:
            files = {"file": f}
            data = {'task_id': task_id}
            response = self.session.post(f"{self.base_url}/files", 
                                        files=files, data=data)
        response.raise_for_status()
        return response.json()
    
    def create_tag(self, name: str) -> Dict[str, Any]:
        """Create a tag.
        
        Args:
            name: Tag name
            
        Returns:
            Created tag object
        """
        data = {
            'name': name,
            'organization_id': self.organization_id
        }
        response = self.session.post(f"{self.base_url}/tags", json=data)
        response.raise_for_status()
        return response.json()
    
    def create_webhook(self, checklist_id: str, url: str, 
                      events: List[str]) -> Dict[str, Any]:
        """Create a webhook for automation.
        
        Args:
            checklist_id: Blueprint ID
            url: Webhook URL
            events: List of events to trigger on
            
        Returns:
            Created webhook object
        """
        data = {
            'checklist_id': checklist_id,
            "url": url,
            'events': events,
            'organization_id': self.organization_id
        }
        response = self.session.post(f"{self.base_url}/webhooks", json=data)
        response.raise_for_status()
        return response.json()