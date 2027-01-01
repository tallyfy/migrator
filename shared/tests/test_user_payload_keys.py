"""
A payload that is posted as it is must carry the address under `email`.

A mass find-replace once turned many keys into `text`, also in the payloads of
people. Where the whole dict is posted, `text` means that the request carries no
address, and nothing raises: the API makes a record without one.

Members are never posted that way. `shared/missing_members.py` takes each value by
name, and `test_missing_members.py` reads what it sends. A guest can be.
"""

import ast
import glob
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ORCHESTRATORS = sorted(glob.glob(os.path.join(REPO_ROOT, '*', 'src', 'main.py')))
TRANSFORMERS = sorted(glob.glob(os.path.join(REPO_ROOT, '*', 'src', 'transformers', '*.py')))
IDS_ORCH = [os.path.relpath(p, REPO_ROOT) for p in ORCHESTRATORS]
IDS_TRANS = [os.path.relpath(p, REPO_ROOT) for p in TRANSFORMERS]


VERBATIM_CREATORS = {'create_guest'}


def _dicts_passed_verbatim(tree):
    """Names handed as the SOLE positional argument to a create_* call.

    This distinction is the whole gate. Where each value is an argument of its
    own, the dict never reaches the wire and `text` is just an internal name.
    """
    names = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in VERBATIM_CREATORS:
            continue
        if len(node.args) == 1 and isinstance(node.args[0], ast.Name) and not node.keywords:
            names.add(node.args[0].id)
    return names


def _emails_keyed_text(path, only_names=None):
    """`{'text': <an email>}` in a dict literal, optionally restricted to the
    dicts assigned to `only_names`."""
    tree = ast.parse(open(path).read())
    findings = []
    for node in ast.walk(tree):
        target_names = set()
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            target_names = {t.id for t in node.targets if isinstance(t, ast.Name)}
            candidate = node.value
        elif isinstance(node, ast.Dict):
            candidate = node
        else:
            continue
        if only_names is not None and not (target_names & only_names):
            continue
        for key, value in zip(candidate.keys, candidate.values):
            if not (isinstance(key, ast.Constant) and key.value == 'text'):
                continue
            rendered = ast.dump(value)
            if 'email' in rendered.lower():
                findings.append(candidate.lineno)
    return sorted(set(findings))


class TestTheEmailIsNotKeyedText:

    @pytest.mark.parametrize('path', ORCHESTRATORS, ids=IDS_ORCH)
    def test_orchestrator_user_payloads_use_email(self, path):
        tree = ast.parse(open(path).read())
        offenders = _emails_keyed_text(path, _dicts_passed_verbatim(tree))
        assert not offenders, (
            f'{os.path.relpath(path, REPO_ROOT)} builds a payload keying an email '
            f'value under "text" at line(s) {offenders}. Clients POST these dicts '
            f'verbatim, so the request would carry no email key.'
        )

    @pytest.mark.parametrize('path', TRANSFORMERS, ids=IDS_TRANS)
    def test_transformer_output_matches_how_its_caller_sends_it(self, path):
        """A transformer whose dict is passed verbatim must use the wire key."""
        vendor = os.path.relpath(path, REPO_ROOT).split(os.sep)[0]
        main_path = os.path.join(REPO_ROOT, vendor, 'src', 'main.py')
        if not os.path.exists(main_path):
            pytest.skip(f'{vendor} has no orchestrator')

        main_tree = ast.parse(open(main_path).read())
        if not _dicts_passed_verbatim(main_tree):
            pytest.skip(f'{vendor} passes discrete kwargs, so `text` never reaches the wire')

        offenders = _emails_keyed_text(path)
        assert not offenders, (
            f'{os.path.relpath(path, REPO_ROOT)} keys an email value under "text" '
            f'at line(s) {offenders}, and {vendor}/src/main.py hands that dict '
            f'straight to a create call that POSTs it verbatim.'
        )

    def test_the_detector_separates_the_two_call_shapes(self):
        """Guard the guard. Only a dict that is posted as it is counts."""
        verbatim = ast.parse(
            "payload = {'text': m.get('email')}\n"
            "client.create_guest(payload)\n"
        )
        assert _dicts_passed_verbatim(verbatim) == {'payload'}

        discrete = ast.parse(
            "payload = {'text': m.get('email')}\n"
            "client.create_guest(email=payload['text'], name='a')\n"
        )
        assert _dicts_passed_verbatim(discrete) == set(), (
            'a discrete-kwarg call must NOT be flagged -- the dict never '
            'reaches the wire'
        )
