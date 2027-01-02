"""
Normalise migrator field definitions into Tallyfy's capture ("form field") shape.

This module covers field **creation** (the definition), which is a different
contract from field **values** -- those live in ``prerun_encoder`` (kick-off
payloads) and ``form_field_values`` (values on an existing process).

There are exactly two ways to create a form field on a template in api-v2, and
neither is a bare ``/{entity}s/{id}/captures`` route:

1. **Step fields** -- ``POST /organizations/{org}/checklists/{checklist_id}/steps/{step_id}/captures``
   (``routes/api.php`` registers this as ``Route::resource('captures', ...)->only(['store', ...])``
   nested under ``checklists/{checklist_id}/steps/{step_id}``, which is why a
   naive grep for ``post('captures'`` misses it). Handler:
   ``Checklists\\StepCapturesController::store``, validated by ``CreateCaptureRequest``.

2. **Kick-off fields** -- there is no ``preruns`` store route. Kick-off fields
   are sent as a ``prerun`` **array on the checklist itself**, accepted by
   ``POST /organizations/{org}/checklists`` (``CreateChecklistRequest``) and
   ``PUT /organizations/{org}/checklists/{id}`` (``UpdateChecklistRequest``).
   Both call ``addCapturesRules($rules, 'prerun')``, so each entry obeys exactly
   the same rules as a step capture.

The validation rules both paths share (``CaptureRequestValidator::addCapturesRules``):

    label       required
    field_type  required, in Capture::$field_types
    required    required, boolean          <- required to be PRESENT, not required to be true
    options     required_if field_type in (radio, dropdown, multiselect)
    options.*.id    required, INTEGER      <- a string id is a 422
    options.*.text  required, string
    columns     required_if field_type = table
    columns.*.id    required, integer
    columns.*.label required, string
    position    integer
    field_validation    a LIST of rules, each one of ``ANSWER_RULE``, for a ``text`` only

The migrator's own ``FieldTransformer`` emits a different shape -- ``type``
rather than ``field_type``, ``select`` rather than ``dropdown``, and options
nested under ``config.options`` as ``{value, label}``. Normalising here keeps
that transformer untouched while still producing a payload the API accepts.
"""

import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

__all__ = [
    'CAPTURE_FIELD_TYPES',
    'OPTION_BEARING_FIELD_TYPES',
    'normalize_capture',
    'normalize_captures',
    'read_capture',
]

#: Mirrors ``Capture::$field_types`` in api-v2.
CAPTURE_FIELD_TYPES = frozenset({
    'text',
    'textarea',
    'radio',
    'dropdown',
    'multiselect',
    'date',
    'email',
    'file',
    'table',
    'assignees_form',
})

#: What Tallyfy gets of a field. It ignores each key that it doesn't know.
CAPTURE_KEYS = frozenset({
    'label', 'field_type', 'required', 'guidance', 'position', 'options', 'columns', 'field_validation',
    'prefix', 'suffix',
})

#: Field types for which api-v2 makes ``options`` mandatory.
OPTION_BEARING_FIELD_TYPES = frozenset({'radio', 'dropdown', 'multiselect'})

#: What is read of an option, and its place. The transformers write more, such as its colour.
OPTION_KEYS = ('id', 'text', 'label', 'name', 'value', 'description', 'order', 'position')

#: The same for a column. In Tallyfy each column takes any text, and has the width that fits.
COLUMN_KEYS = ('id', 'label', 'text', 'name', 'width')

#: The rules for an answer that Tallyfy takes in ``field_validation``. ``required`` isn't one
#: of them, because a field has a key of its own for it.
ANSWER_RULE = re.compile(r'numeric|integer|string|email|phone|alpha|alpha_num|alpha_dash|url|(max|min):[0-9]+')

#: Source ``type`` values that do not match a Tallyfy field type 1:1.
_FIELD_TYPE_ALIASES = {
    'select': 'dropdown',
    'dropdown_select': 'dropdown',
    'single_select': 'dropdown',
    'multi_select': 'multiselect',
    'multiselect_list': 'multiselect',
    'checkbox': 'multiselect',
    'checklist': 'multiselect',
    'checklist_horizontal': 'multiselect',
    'checklist_vertical': 'multiselect',
    'radio_horizontal': 'radio',
    'radio_vertical': 'radio',
    'long_text': 'textarea',
    'short_text': 'text',
    'number': 'text',
    'phone': 'text',
    'url': 'text',
    'datetime': 'date',
    'due_date': 'date',
    'user': 'assignees_form',
    'users': 'assignees_form',
    'member': 'assignees_form',
    'members': 'assignees_form',
    'assignee_select': 'assignees_form',
    'files': 'file',
    'file_upload': 'file',
    'radio_buttons': 'radio',
    'assignee_picker': 'assignees_form',
}


def _coerce_option_id(raw: Any, position: int) -> int:
    """
    api-v2 requires ``options.*.id`` to be an integer. Source systems routinely
    key options by slug or UUID, so fall back to the option's position rather
    than sending a string and taking a 422.
    """
    if isinstance(raw, bool):
        return position
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except (TypeError, ValueError):
            return position
    return position


def _has_numeric_id(raw: Any) -> bool:
    """Return True when the raw id resolves to an integer from the source value
    rather than falling back to the positional index."""
    if isinstance(raw, bool) or raw is None:
        return False
    if isinstance(raw, int):
        return True
    if isinstance(raw, str):
        try:
            int(raw.strip())
            return True
        except (TypeError, ValueError):
            return False
    return False


def _fill_generated_ids(
    entries: List[Dict[str, Any]],
    needs_generated_id: List[int],
    taken_ids: set,
) -> None:
    """
    Number the entries whose source id was not numeric, skipping any id already
    claimed by one that was.

    Generating from the positional index instead collides: ``[{id: 2}, {id: 'slug'}]``
    yields two entries both numbered 2, and the API's option ids stop identifying
    an option uniquely.
    """
    next_id = 1
    for idx in needs_generated_id:
        while next_id in taken_ids:
            next_id += 1
        entries[idx]['id'] = next_id
        taken_ids.add(next_id)
        next_id += 1


def _option_text(option: Dict[str, Any]) -> Any:
    return option.get('text', option.get('label', option.get('name', option.get('value'))))


def _normalize_options(raw_options: Any) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    if not isinstance(raw_options, Iterable) or isinstance(raw_options, (str, bytes, dict)):
        return normalized

    needs_generated_id: List[int] = []
    taken_ids: set = set()

    for index, option in enumerate(raw_options, start=1):
        if isinstance(option, dict):
            text = _option_text(option)
            raw_id = option.get('id', option.get('value'))
        else:
            # Some transformers emit a bare list of strings.
            text = option
            raw_id = None

        if text is None:
            continue

        entry: Dict[str, Any] = {
            'id': 0,
            'text': str(text),
        }
        if isinstance(option, dict) and option.get('description'):
            entry['description'] = str(option['description'])

        if _has_numeric_id(raw_id):
            entry['id'] = _coerce_option_id(raw_id, index)
            taken_ids.add(entry['id'])
        else:
            needs_generated_id.append(len(normalized))

        normalized.append(entry)

    _fill_generated_ids(normalized, needs_generated_id, taken_ids)
    return normalized


def _more_about(entries: Any, name_of: Callable, keys: Tuple[str, ...]) -> Dict[Any, Dict[str, Any]]:
    """What the transformer wrote of each option or column, and nobody reads."""
    return {
        name_of(entry): {key: value for key, value in entry.items() if key not in keys and (key, value) != ('type', 'text')}
        for entry in entries or [] if isinstance(entry, dict)}


def _column_label(column: Dict[str, Any]) -> Any:
    return column.get('label', column.get('text', column.get('name')))


def _normalize_columns(raw_columns: Any) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    if not isinstance(raw_columns, Iterable) or isinstance(raw_columns, (str, bytes, dict)):
        return normalized

    needs_generated_id: List[int] = []
    taken_ids: set = set()

    for index, column in enumerate(raw_columns, start=1):
        if isinstance(column, dict):
            label = _column_label(column)
            raw_id = column.get('id')
        else:
            label = column
            raw_id = None

        if label is None:
            continue

        entry: Dict[str, Any] = {'id': 0, 'label': str(label)}

        # Same collision hazard as options: a table's column ids must stay
        # distinct, because a table VALUE is matched to its columns by id.
        if _has_numeric_id(raw_id):
            entry['id'] = _coerce_option_id(raw_id, index)
            taken_ids.add(entry['id'])
        else:
            needs_generated_id.append(len(normalized))

        normalized.append(entry)

    _fill_generated_ids(normalized, needs_generated_id, taken_ids)

    return normalized


def _answer_rules(rules: List[str], field_type: str) -> List[str]:
    """The rules that Tallyfy follows, in the order in which its app reads them.

    These are the kind of the answer, its minimum and its maximum. The app reads them by their
    place, so a kind with only one limit would stop the form. Only a short text has rules.
    """
    known = [rule for rule in rules if field_type == 'text' and ANSWER_RULE.fullmatch(rule)]
    kind = [rule for rule in known if ':' not in rule][:1]
    limits = [rule for limit in ('min:', 'max:') for rule in [r for r in known if r.startswith(limit)][:1]]
    return [*(kind or ['string']), *limits] if len(limits) == 2 else kind or limits


def normalize_capture(capture: Dict[str, Any], position: Optional[int] = None) -> Dict[str, Any]:
    """
    Return a copy of ``capture`` in the shape ``CreateCaptureRequest`` accepts.

    Args:
        capture: A field definition as emitted by a migrator ``FieldTransformer``.
        position: Optional 1-based position to stamp onto the field.

    Returns:
        A new dict safe to send as a step-capture body or as one entry of a
        checklist ``prerun`` array.

    Raises:
        TypeError: If ``capture`` is not a dict. Bare strings reaching this
            function mean an upstream transformer is malformed, and silently
            coercing them would recreate the class of bug this module exists to
            prevent.
    """
    return read_capture(capture, position)[0]


def read_capture(capture: Dict[str, Any], position: Optional[int] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The field as :func:`normalize_capture` returns it, and what Tallyfy has no place for."""
    if not isinstance(capture, dict):
        raise TypeError(
            'capture must be a dict describing a form field, got '
            f'{type(capture).__name__}: {capture!r}. An upstream transformer is '
            'emitting a malformed field definition.'
        )

    normalized = dict(capture)

    # Tallyfy gives a new field its id, and refuses one that it doesn't know.
    normalized.pop('id', None)

    # ``type`` -> ``field_type``, honouring aliases such as select -> dropdown.
    raw_type = normalized.pop('type', None)
    field_type = normalized.get('field_type', raw_type)
    if isinstance(field_type, str):
        field_type = _FIELD_TYPE_ALIASES.get(field_type, field_type)
    if field_type not in CAPTURE_FIELD_TYPES:
        # Tallyfy has no equivalent (Process Street's signature/location/rating/
        # slider/time all land here). Falling back to `text` preserves the value,
        # but doing it SILENTLY is how a downgrade goes unnoticed for months.
        if field_type is not None:
            logger.warning(
                "Field type %r has no Tallyfy equivalent; field %r will be "
                "migrated as `text` and its original type is lost.",
                field_type, capture.get('label') or capture.get('name'),
            )
            normalized['type'] = field_type
        field_type = 'text'
    normalized['field_type'] = field_type

    # ``label`` is required. A ``name`` beside it is a name for machines.
    names = [normalized.pop(key, None) for key in ('label', 'name', 'title')]
    label = next(filter(None, names), names[-1])
    normalized['label'] = str(label) if label is not None else 'Untitled field'

    # The text below the label. Each transformer has its own name for it.
    texts = [normalized.pop(key, None) for key in ('guidance', 'description', 'help_text')]
    texts = list(dict.fromkeys(text for text in texts if text))
    if texts:
        normalized['guidance'] = '\n'.join(texts)

    # ``required`` must be PRESENT and boolean.  Some transformers (Pipefy,
    # Process Street) emit ``is_required`` instead of ``required``.
    is_required = normalized.pop('is_required', False)
    normalized['required'] = bool(normalized.get('required', is_required))

    # The transformers write the rules for an answer in one text, such as "email|required".
    # A rule that Tallyfy doesn't follow stays under ``validation``, for the report. The field
    # itself says that it is required, a date or an email.
    rules = normalized.pop('field_validation', None) or normalized.pop('validation', None) or []
    if isinstance(rules, str):
        rules = rules.split('|')
    if isinstance(rules, dict):
        # Its type is the type of the field once more.
        normalized['validation'], rules = {key: rule for key, rule in rules.items() if key != 'type'}, []
    if raw_type == 'number':
        rules = list(dict.fromkeys(['numeric', *rules]))
    sent = _answer_rules(rules, field_type)
    not_sent = [rule for rule in rules if rule not in [*sent, 'required', field_type]]
    if sent:
        normalized['field_validation'] = sent
    if not_sent:
        normalized['validation'] = not_sent

    # Options may arrive nested under ``config``.
    config = normalized.get('config')
    raw_options = normalized.get('options')
    raw_columns = normalized.get('columns')
    if isinstance(config, dict):
        config = dict(config)
        if raw_options is None and 'options' in config:
            raw_options = config.pop('options')
        if raw_columns is None and 'columns' in config:
            raw_columns = config.pop('columns')
        normalized['config'] = config

    if field_type in OPTION_BEARING_FIELD_TYPES:
        options = _normalize_options(raw_options)
        if not options:
            # api-v2 rejects an option-bearing field with no options. A single
            # placeholder keeps the field (and therefore its values) migrating
            # instead of failing the whole template.
            options = [{'id': 1, 'text': str(normalized['label'])}]
            normalized['made_up_options'] = [str(normalized['label'])]
        if field_type == 'radio' and len(options) < 2:
            normalized['field_type'] = 'dropdown'  # Tallyfy refuses a radio with one option.
        normalized['options'] = options
        normalized['more_about_options'] = _more_about(raw_options, _option_text, OPTION_KEYS)
    elif raw_options is not None:
        normalized.pop('options', None)
        normalized['unused_options'] = raw_options

    if field_type == 'table':
        columns = _normalize_columns(raw_columns)
        if not columns:
            columns = [{'id': 1, 'label': str(normalized['label'])}]
            normalized['made_up_columns'] = [str(normalized['label'])]
        normalized['columns'] = columns
        normalized['more_about_columns'] = _more_about(raw_columns, _column_label, COLUMN_KEYS)
    elif raw_columns is not None:
        normalized.pop('columns', None)
        normalized['unused_columns'] = raw_columns

    if position is not None:
        normalized['position'] = int(position)

    field = {key: value for key, value in normalized.items() if key in CAPTURE_KEYS}
    return field, {key: value for key, value in normalized.items() if key not in CAPTURE_KEYS}


def normalize_captures(captures: Any) -> List[Dict[str, Any]]:
    """
    Normalise a list of field definitions, stamping 1-based positions.

    Non-dict entries raise ``TypeError`` via :func:`normalize_capture` rather
    than being skipped, so a malformed transformer surfaces loudly.
    """
    if captures is None:
        return []
    if not isinstance(captures, list):
        raise TypeError(
            f'captures must be a list of field definitions, got {type(captures).__name__}: '
            f'{captures!r}. An upstream transformer is emitting a malformed value.'
        )
    return [normalize_capture(capture, position=index) for index, capture in enumerate(captures, start=1)]
