"""
SurveyMonkey Field Transformer
Transforms SurveyMonkey question types to Tallyfy fields
"""

import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class FieldTransformer:
    """Transform SurveyMonkey questions to Tallyfy fields"""

    def __init__(self, ai_client: Optional[Any] = None):
        """Initialize field transformer"""
        self.ai_client = ai_client

        # SurveyMonkey question family/subtype to Tallyfy field type mappings
        # SurveyMonkey questions have a 'family' and 'subtype' structure
        self.type_map = {
            # Single choice questions
            'single_choice': 'radio',
            'single_choice:vertical': 'radio',
            'single_choice:horiz': 'radio',
            'single_choice:menu': 'dropdown',

            # Multiple choice questions
            'multiple_choice': 'multiselect',
            'multiple_choice:vertical': 'multiselect',

            # Dropdown
            'dropdown': 'dropdown',

            # Open-ended text
            'open_ended': 'text',
            'open_ended:single': 'text',
            'open_ended:multi': 'textarea',
            'open_ended:essay': 'textarea',
            'open_ended:numerical': 'text',  # With numeric validation

            # Matrix / rating scale
            'matrix': 'textarea',       # Flattened as text
            'matrix:single': 'textarea',
            'matrix:multi': 'textarea',
            'matrix:rating': 'textarea',
            'matrix:menu': 'textarea',

            # Ranking
            'ranking': 'textarea',      # Serialized as ordered text

            # Demographic
            'demographic': 'text',      # Several boxes become one textarea

            # DateTime
            'datetime': 'date',
            'datetime:date': 'date',
            'datetime:time': 'text',
            'datetime:both': 'text',    # Combined date/time as text

            # File upload
            'file_upload': 'file',

            # Slider / star rating
            'slider': 'text',           # Numeric value as text
            'slider:star_rating': 'text',

            # Presentation / text elements (non-input)
            'presentation': None,       # Skip display-only elements
            'presentation:text': None,
            'presentation:image': None,
            'presentation:descriptive_text': None,

            # Image choice
            'image_choice': 'radio',
            'image_choice:single_answer': 'radio',
            'image_choice:multi_answer': 'multiselect',
        }

        logger.info("SurveyMonkey field transformer initialized")

    def transform(self, question: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Transform single SurveyMonkey question to Tallyfy field"""
        family = question.get('family', '')
        subtype = question.get('subtype', '')

        # Build lookup key: try family:subtype first, then family alone
        lookup_key = f"{family}:{subtype}" if subtype else family
        tallyfy_type = self.type_map.get(lookup_key)

        # Fallback to family-only lookup
        if tallyfy_type is None and lookup_key != family:
            tallyfy_type = self.type_map.get(family)

        # Skip presentation/display-only elements
        if tallyfy_type is None and family in ['presentation']:
            return None

        # Default to text for unknown types
        if tallyfy_type is None:
            tallyfy_type = 'text'
            logger.warning(f"Unknown question type '{family}:{subtype}', defaulting to text")

        # Build base field
        tallyfy_field = {
            'type': tallyfy_type,
            'label': self._clean_heading(question.get('headings', [{}])[0].get('heading', 'Untitled Question')),
            'name': f"field_{question.get('id', '')}",
            # `or {}`, not a default. SurveyMonkey sends "required": null for an
            # optional question, and a default only applies when the key is
            # ABSENT -- a present null still comes back as None and
            # None.get('text') raises. The same file already guards it
            # correctly at _build_validation_rules ("if required and
            # required.get('text')"), which is how we know the shape is real.
            'required': (question.get('required') or {}).get('text', '') != '',
            'help_text': question.get('headings', [{}])[0].get('description', ''),
            'metadata': {
                'surveymonkey_id': question.get('id'),
                'surveymonkey_family': family,
                'surveymonkey_subtype': subtype,
                'surveymonkey_position': question.get('position')
            }
        }

        answers = question.get('answers') or {}
        other = answers.get('other') or {}
        if isinstance(other, list):  # SurveyMonkey's API reference shows it in a list
            other = other[0]

        # Handle choice-based questions (single_choice, multiple_choice, dropdown)
        if family in ['single_choice', 'multiple_choice', 'dropdown', 'image_choice']:
            choices = answers.get('choices', []) or answers.get('rows', [])
            tallyfy_field['options'] = self._transform_choices(choices)

            # Handle "other" option
            if other.get('is_answer_choice'):
                tallyfy_field['options'].append({
                    'value': 'other',
                    'label': other.get('text', 'Other')
                })
                other = {}

        # Tallyfy has no place for a comment beside the answer, for the look of a question or
        # for its sorting, so the report names them
        tallyfy_field['comment_field'] = other.get('text')
        tallyfy_field['display_options'] = question.get('display_options')
        tallyfy_field['sorting'] = question.get('sorting')

        # Handle matrix questions
        if family == 'matrix':
            rows = answers.get('rows', [])
            choices = answers.get('choices') or answers.get('cols') or []

            tallyfy_field['guidance'] = self._format_matrix_help(rows, choices)
            tallyfy_field['metadata']['matrix_rows'] = len(rows)
            tallyfy_field['metadata']['matrix_columns'] = len(choices)

        # Handle ranking questions
        if family == 'ranking':
            choices = answers.get('choices', [])
            tallyfy_field['guidance'] = 'Rank the following items in order of preference:\n' + \
                '\n'.join(f"- {c.get('text', '')}" for c in choices)

        # Handle slider / star rating
        if family == 'slider':
            tallyfy_field['guidance'] = f"Scale: {answers.get('min', 0)} to {answers.get('max', 100)}"

        # Handle datetime
        if family == 'datetime':
            if subtype == 'both':
                tallyfy_field['guidance'] = 'Enter date and time'

        # One field takes what somebody writes into all the boxes, so the text below it names them
        boxes = self._name_boxes(answers) if family in ['open_ended', 'demographic', 'datetime'] else []
        if boxes:
            above = tallyfy_field.get('guidance', 'Please give:')
            tallyfy_field['guidance'] = '\n'.join([above, *boxes])
        if len(boxes) > 1:
            tallyfy_field['type'] = 'textarea'

        # Add validation rules
        tallyfy_field['validation'] = self._get_validation(family, subtype, question)

        return tallyfy_field

    def _clean_heading(self, heading: str) -> str:
        """Clean HTML from question heading"""
        if not heading:
            return 'Untitled Question'

        # Strip basic HTML tags
        import re
        clean = re.sub(r'<[^>]+>', '', heading)
        return clean.strip() or 'Untitled Question'

    def _transform_choices(self, choices: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Transform SurveyMonkey choices to Tallyfy options"""
        options = []

        for choice in choices:
            option = {
                'value': str(choice.get('id', choice.get('text', ''))),
                'label': choice.get('text', '')
            }

            # An option in Tallyfy has a text and no image
            if choice.get('image'):
                option['description'] = f"Image: {choice['image'].get('url', '')}"

            options.append(option)

        return options

    def _format_matrix_help(self, rows: List[Dict], choices: List[Dict]) -> str:
        """Format matrix question as help text for textarea"""
        lines = ['Matrix question - please provide answers for each row:']
        row_labels = [r.get('text', f'Row {i+1}') for i, r in enumerate(rows)]
        col_labels = []
        for i, c in enumerate(choices):
            label = c.get('text') or f'Column {i+1}'
            # Each column of a menu has choices of its own
            if c.get('choices'):
                label += f" ({', '.join(choice.get('text', '') for choice in c['choices'])})"
            col_labels.append(label)

        if col_labels:
            lines.append(f"Columns: {', '.join(col_labels)}")
        for label in row_labels:
            lines.append(f"- {label}: [your answer]")

        return '\n'.join(lines)

    def _name_boxes(self, answers: Dict[str, Any]) -> List[str]:
        """Name the boxes of one question, without those that are switched off"""
        names = []
        for box in answers.get('rows') or answers.get('choices') or []:
            name = box.get('text') or box.get('type')
            if name and box.get('visible', True):
                names.append(f"- {name}{' (required)' if box.get('required') else ''}")
        return names

    def _get_validation(self, family: str, subtype: str,
                       question: Dict[str, Any]) -> Optional[str]:
        """Get validation rules for field"""
        rules = []

        # Type-specific validation
        if family == 'open_ended':
            validation = question.get('validation') or {}
            if subtype == 'numerical' or validation.get('type') in ('integer', 'decimal'):
                rules.append('numeric')
            elif validation.get('type') == 'email':
                rules.append('email')
            for limit in ('min', 'max', 'sum'):
                value = validation.get(limit, validation.get(f'{limit}_length'))
                if value not in (None, ''):
                    rules.append(f'{limit}:{value}')

        elif family == 'datetime' and subtype == 'date':
            rules.append('date')

        # Required validation
        required = question.get('required', {})
        if required and required.get('text'):
            rules.append('required')

        return '|'.join(rules) if rules else None

    def transform_batch(self, questions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Transform multiple questions"""
        transformed = []

        for question in questions:
            result = self.transform(question)
            if result:
                transformed.append(result)

        logger.info(f"Transformed {len(transformed)} fields from {len(questions)} SurveyMonkey questions")
        return transformed

    def analyze_field_complexity(self, question: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze question transformation complexity"""
        family = question.get('family', 'unknown')
        subtype = question.get('subtype', '')

        complexity = {
            'question_id': question.get('id'),
            'question_family': family,
            'question_subtype': subtype,
            'complexity': 'simple',
            'issues': []
        }

        # Check for complex features
        if family == 'matrix':
            answers = question.get('answers', {})
            rows = len(answers.get('rows', []))
            cols = len(answers.get('choices', []))
            if rows * cols > 20:
                complexity['complexity'] = 'complex'
                complexity['issues'].append(f'Large matrix ({rows}x{cols}) flattened to textarea')
            else:
                complexity['complexity'] = 'medium'
                complexity['issues'].append('Matrix question flattened to textarea')

        if family == 'ranking':
            choices = len(question.get('answers', {}).get('choices', []))
            if choices > 10:
                complexity['complexity'] = 'medium'
                complexity['issues'].append(f'Ranking with {choices} items serialized as text')

        if family == 'demographic':
            complexity['complexity'] = 'medium'
            complexity['issues'].append('Several boxes become one text field')

        if family == 'file_upload':
            complexity['complexity'] = 'medium'
            complexity['issues'].append('File upload - size limits may apply')

        if family == 'slider':
            complexity['issues'].append('Slider converted to text input')

        if family == 'image_choice':
            complexity['issues'].append('Image choice labels only - images not displayed')

        return complexity
