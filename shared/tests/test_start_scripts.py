"""
What each migrate.sh hands on to its migrator.

The scripts run for real. Only python and pip are replaced, by shell functions
that write down how they were called.
"""

import os
import shutil
import subprocess

import pytest

from test_missing_members import MIGRATORS, REPO_ROOT, SWITCH

# A migrator whose migrate.sh is empty is started with python3 src/main.py.
SCRIPTS = {vendor: os.path.join(REPO_ROOT, vendor, 'migrate.sh') for vendor in MIGRATORS}
STARTED_BY_SCRIPT = [vendor for vendor, script in SCRIPTS.items() if os.path.getsize(script)]

FUNCTIONS = """
python3() {
    case "$*" in
        *main*) echo "DRY_RUN=$(printenv DRY_RUN) $*" >> calls ;;
        *) echo "Python 3.12" ;;
    esac
}
python() { python3 "$@"; }
pip() { :; }
deactivate() { :; }
"""
SETTINGS = [
    'ASANA_ACCESS_TOKEN', 'DATABASE_URL', 'KISSFLOW_SUBDOMAIN', 'KISSFLOW_ACCOUNT_ID', 'KISSFLOW_ACCESS_KEY_ID',
    'KISSFLOW_ACCESS_KEY_SECRET', 'MONDAY_API_TOKEN', 'PIPEFY_API_TOKEN', 'PIPEFY_ORG_ID', 'PROCESS_STREET_API_KEY',
    'TALLYFY_API_KEY', 'TALLYFY_API_TOKEN', 'TALLYFY_CLIENT_ID', 'TALLYFY_CLIENT_SECRET', 'TALLYFY_ORGANIZATION',
    'TALLYFY_ORGANIZATION_ID', 'TALLYFY_ORG_ID', 'TALLYFY_ORG_SLUG',
]
# What somebody types when the script asks whether to go on.
ANSWERS = {'kissflow': 'yes\n', 'monday': '1\n', 'pipefy': 'y', 'process-street': 'yes\n'}


def call(vendor, folder, *switches, **settings):
    """Runs the script and returns the one call of the migrator."""
    shutil.copy(SCRIPTS[vendor], folder)
    (folder / 'venv' / 'bin').mkdir(parents=True)
    (folder / 'venv' / 'bin' / 'activate').touch()
    (folder / 'functions').write_text(FUNCTIONS)
    (folder / '.env').write_text(''.join(f'{name}=work\n' for name in SETTINGS))
    run = subprocess.run(
        ['bash', 'migrate.sh', *switches], cwd=folder, input=ANSWERS.get(vendor, ''), capture_output=True, text=True,
        env={**os.environ, 'BASH_ENV': 'functions', 'CONFIG_FILE': '.env', **settings}, timeout=60,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    calls = (folder / 'calls').read_text().splitlines()
    assert len(calls) == 1
    return calls[0]


def test_the_scripts_are_found():
    assert set(MIGRATORS) - set(STARTED_BY_SCRIPT) == {'typeform'}


@pytest.mark.parametrize('vendor', STARTED_BY_SCRIPT)
class TestStartScript:

    def test_invites_nobody_by_itself(self, vendor, tmp_path):
        assert SWITCH not in call(vendor, tmp_path)

    def test_hands_the_switch_on(self, vendor, tmp_path):
        assert call(vendor, tmp_path, SWITCH).count(SWITCH) == 1

    def test_a_dry_run_stays_one(self, vendor, tmp_path):
        handed_on = call(vendor, tmp_path, SWITCH, DRY_RUN='true')
        assert '--dry-run' in handed_on or handed_on.startswith('DRY_RUN=true ')
