"""
SurveyMonkey Instance Transformer
Transforms SurveyMonkey survey responses to Tallyfy processes
"""

import logging
import os
import sys
from typing import Dict, Any, Callable, List, Optional
from datetime import datetime
import json

# Vendor entry points run as scripts, so only `surveymonkey/src` is on sys.path
# and `import shared` would fail. Prepend the repo root so the shared encoder is
# genuinely importable rather than silently falling back to the untyped path.
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

try:  # Typed encoder: keys kick-off values by timeline_id and encodes per type.
    from shared.prerun_encoder import build_prerun_payload
except ImportError as _exc:  # Standalone deployment without the shared package.
    build_prerun_payload = None
    _ENCODER_IMPORT_ERROR = _exc
else:
    _ENCODER_IMPORT_ERROR = None

logger = logging.getLogger(__name__)


# The families of questions whose field in Tallyfy has choices
CHOICES = ('single_choice', 'multiple_choice', 'dropdown', 'image_choice')


class InstanceTransformer:
    """Transform SurveyMonkey responses to Tallyfy processes"""

    def __init__(self, ai_client: Optional[Any] = None, label_of: Callable[[str], str] = str):
        """Initialize instance transformer. `label_of` gives the label that a heading has in Tallyfy."""
        self.ai_client = ai_client
        self.label_of = label_of
        logger.info("SurveyMonkey instance transformer initialized")

    def transform(self, response: Dict[str, Any], blueprint_id: str,
                 survey_structure: Optional[Dict[str, Any]] = None,
                 kickoff_fields: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Transform single SurveyMonkey response to Tallyfy process.

        kickoff_fields: the target template's kick-off field definitions, needed
        to key prerun values by timeline_id. Without them the API accepts the
        launch and silently discards every value.
        """

        # Extract response metadata
        response_id = response.get('id', '')
        date_created = response.get('date_created')
        date_modified = response.get('date_modified')

        # Build question ID to heading map from survey structure
        question_map = {}
        if survey_structure:
            for page in survey_structure.get('pages', []):
                for question in page.get('questions', []):
                    q_id = question.get('id')
                    heading = self.label_of(question.get('headings', [{}])[0].get('heading', ''))
                    question_map[q_id] = {
                        'heading': heading,
                        'family': question.get('family', ''),
                        'names': self._names(question.get('answers') or {})
                    }

        # Extract answers from response pages.
        #
        # The key must end up as the Tallyfy kick-off field's timeline_id. A
        # SurveyMonkey question id is not one, so values are keyed by the
        # question HEADING -- the identifier shared with the Tallyfy kick-off
        # field, whose label was generated from it -- and then resolved to
        # timeline_ids by the shared encoder. Keying by `field_<question id>`
        # (the previous behaviour) meant the API discarded every value.
        raw_values: Dict[str, Any] = {}
        unnamed: List[str] = []
        unplaced: List[str] = []
        for page in response.get('pages', []):
            for question in page.get('questions', []):
                question_id = question.get('id', '')
                definition = question_map.get(question_id, {})

                answers = question.get('answers', [])
                if definition.get('family') in CHOICES:
                    # What somebody wrote as "Other" or as a comment. The field only takes its own choices.
                    unplaced += [f"{definition['heading']}: {answer['text']}" for answer in answers
                                 if answer.get('other_id') and answer.get('text')]
                value = self._extract_answer_value(answers, definition)
                if value is None:
                    continue

                heading = definition.get('heading')
                if not heading:
                    unnamed.append(question_id or '<unknown>')
                    continue

                raw_values[heading] = value

        if unnamed:
            raise ValueError(
                "Cannot map SurveyMonkey answers to Tallyfy kick-off fields: no "
                f"heading is available for question id(s) {sorted(set(unnamed))}. "
                "Pass the full survey structure to transform()."
            )

        prerun_data: Dict[str, Any] = {}
        if raw_values:
            if build_prerun_payload is None:
                raise RuntimeError(
                    "The shared prerun encoder is unavailable, so kick-off values "
                    "cannot be keyed by timeline_id and would be silently discarded "
                    f"by the API. Original import error: {_ENCODER_IMPORT_ERROR}"
                )
            if not kickoff_fields:
                raise ValueError(
                    "Cannot build prerun data without the target template's kick-off "
                    "field definitions. SurveyMonkey question ids and headings are not "
                    "Tallyfy timeline_ids, so the API would discard every value. Fetch "
                    "them with shared.kickoff_fields.KickoffFieldCache and pass them "
                    "as kickoff_fields."
                )
            prerun_data = build_prerun_payload(raw_values, kickoff_fields, strict=True)

        # Get respondent info
        respondent = self._get_respondent_info(response)

        # Create process
        process = {
            'checklist_id': blueprint_id,
            'name': f"Response from {respondent['name']} - {response_id[:8]}",
            'prerun': prerun_data,
            'unplaced': unplaced,
            'metadata': {
                'source': 'surveymonkey',
                'surveymonkey_response_id': response_id,
                'date_created': date_created,
                'date_modified': date_modified,
                'response_status': response.get('response_status', 'completed'),
                'collection_mode': response.get('collection_mode'),
                'collector_id': response.get('collector_id'),
                'respondent': respondent,
                'ip_address': response.get('ip_address'),
                'total_time': response.get('total_time'),
                'logic_path': response.get('logic_path', {})
            }
        }

        # Add custom variables if present
        custom_variables = response.get('custom_variables', {})
        if custom_variables:
            process['metadata']['custom_variables'] = custom_variables

        return process

    @staticmethod
    def _names(parts: Dict[str, Any]) -> Dict[str, str]:
        """The text of each choice, column and row of a question by its id, because an answer only has the ids.
        A row without others beside it needs no name."""
        rows, columns = parts.get('rows') or [], parts.get('cols') or []
        named = [*(parts.get('choices') or []), *columns, *(rows if len(rows) > 1 else [])]
        for column in columns:
            named += column.get('choices') or []
        other = parts.get('other') or {}
        if isinstance(other, list):  # As in the field transformer
            other = other[0]
        if other.get('is_answer_choice'):
            named.append({'text': 'Other', **other})
        return {
            str(part.get('id')): str(part.get('text') or part.get('type') or part.get('weight') or part.get('id'))
            for part in named
        }

    def _extract_answer_value(self, answers: List[Dict[str, Any]],
                             question_info: Dict[str, Any]) -> Any:
        """
        The value for the field of a question, from what SurveyMonkey answers:
        - choices: {"choice_id"}, and {"other_id", "text"} for "Other" or a comment
        - a matrix, also to rank its rows: {"row_id", "choice_id"}, with a "col_id" in a menu
        - a text, a number, a date or a slider: {"text"}, with a "row_id" when there are several boxes
        - a file: {"download_url"}
        """
        names = question_info.get('names', {})
        if question_info.get('family') in CHOICES:
            # A comment beside the choices has no name
            picked = [names.get(str(answer['other_id'])) if answer.get('other_id')
                      else names.get(str(answer.get('choice_id'))) or answer.get('text') or json.dumps(answer) for answer in answers]
            return [choice for choice in picked if choice] or None

        if question_info.get('family') == 'file_upload':
            return [answer['download_url'] for answer in answers if answer.get('download_url')] or None

        lines = []
        for answer in answers:
            place = [names[str(answer[key])] for key in ('row_id', 'col_id') if str(answer.get(key)) in names]
            value = answer['text'] if 'text' in answer else names.get(str(answer.get('choice_id'))) or json.dumps(answer)
            if value:
                lines.append(f"{', '.join(place)}: {value}" if place else str(value))
        return '\n'.join(lines) or None

    def _get_respondent_info(self, response: Dict[str, Any]) -> Dict[str, Any]:
        """Extract respondent information"""
        respondent = {
            'name': 'Anonymous',
            'email': None,
            'ip_address': response.get('ip_address'),
            'collection_mode': response.get('collection_mode'),
            'total_time': response.get('total_time')
        }

        # Check custom variables for identifying info
        custom_vars = response.get('custom_variables', {})
        if 'email' in custom_vars:
            respondent['email'] = custom_vars['email']
            respondent['name'] = custom_vars['email'].split('@')[0]
        if 'name' in custom_vars:
            respondent['name'] = custom_vars['name']
        if 'first_name' in custom_vars:
            respondent['name'] = custom_vars.get('first_name', '')
            if 'last_name' in custom_vars:
                respondent['name'] += f" {custom_vars['last_name']}"

        # Check metadata for email collector data
        metadata = response.get('metadata', {})
        if metadata.get('respondent'):
            resp_meta = metadata['respondent']
            if resp_meta.get('email'):
                respondent['email'] = resp_meta['email']
            if resp_meta.get('first_name'):
                respondent['name'] = f"{resp_meta.get('first_name', '')} {resp_meta.get('last_name', '')}".strip()

        return respondent

    def analyze_response_patterns(self, responses: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Analyze response patterns for insights"""
        analysis = {
            'total_responses': len(responses),
            'completion_rate': 0,
            'average_completion_time': 0,
            'status_distribution': {},
            'collection_mode_distribution': {},
            'date_range': {'earliest': None, 'latest': None}
        }

        completed_count = 0
        total_time = 0
        time_count = 0

        for response in responses:
            # Status distribution
            status = response.get('response_status', 'unknown')
            analysis['status_distribution'][status] = \
                analysis['status_distribution'].get(status, 0) + 1

            if status == 'completed':
                completed_count += 1

            # Collection mode distribution
            mode = response.get('collection_mode', 'unknown')
            analysis['collection_mode_distribution'][mode] = \
                analysis['collection_mode_distribution'].get(mode, 0) + 1

            # Completion time
            total_time_val = response.get('total_time')
            if total_time_val and isinstance(total_time_val, (int, float)):
                total_time += total_time_val
                time_count += 1

            # Date range
            date_created = response.get('date_created')
            if date_created:
                if not analysis['date_range']['earliest'] or date_created < analysis['date_range']['earliest']:
                    analysis['date_range']['earliest'] = date_created
                if not analysis['date_range']['latest'] or date_created > analysis['date_range']['latest']:
                    analysis['date_range']['latest'] = date_created

        # Calculate rates
        if responses:
            analysis['completion_rate'] = (completed_count / len(responses)) * 100

        if time_count > 0:
            analysis['average_completion_time'] = total_time / time_count

        return analysis

    def map_partial_response(self, response: Dict[str, Any], blueprint_id: str,
                            survey_structure: Optional[Dict[str, Any]] = None,
                            kickoff_fields: Optional[List[Dict[str, Any]]] = None
                            ) -> Optional[Dict[str, Any]]:
        """Handle partial/incomplete responses"""

        response_status = response.get('response_status', 'completed')

        # Use AI to determine how to handle partial data if available
        if self.ai_client and self.ai_client.enabled:
            strategy = self.ai_client.make_decision('handle_partial_response.txt', {
                'response_status': response_status,
                'completion_percentage': self._calculate_completion(response, survey_structure),
                'total_time': response.get('total_time', 0)
            })

            if strategy and strategy.get('confidence', 0) > 0.7:
                if strategy['action'] == 'create_draft':
                    process = self.transform(response, blueprint_id, survey_structure, kickoff_fields)
                    process['status'] = 'draft'
                    process['metadata']['partial'] = True
                    return process
                elif strategy['action'] == 'skip':
                    return None

        # Fallback: Create draft if partially completed
        if response_status == 'partial':
            completion = self._calculate_completion(response, survey_structure)
            if completion > 50:
                process = self.transform(response, blueprint_id, survey_structure, kickoff_fields)
                process['status'] = 'draft'
                process['metadata']['partial'] = True
                return process

        return None

    def _calculate_completion(self, response: Dict[str, Any],
                             survey_structure: Optional[Dict[str, Any]] = None) -> float:
        """Calculate response completion percentage"""
        if response.get('response_status') == 'completed':
            return 100.0

        # Count answered questions
        answered = 0
        for page in response.get('pages', []):
            for question in page.get('questions', []):
                if question.get('answers'):
                    answered += 1

        # Get total questions from survey structure
        total_questions = 0
        if survey_structure:
            for page in survey_structure.get('pages', []):
                total_questions += len(page.get('questions', []))
        else:
            # Estimate
            total_questions = max(answered * 2, 20)

        return min((answered / max(total_questions, 1)) * 100, 95)
