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
        *main*) echo "$*" >> calls; return "${ENDS_WITH:-0}" ;;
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


# A dry run from one place, and what the other place says about it.
DRY_RUNS = [
    (['--dry-run'], '', {}),
    (['--dry-run'], 'DRY_RUN=false', {}),
    (['--dry-run'], '', {'DRY_RUN': 'false'}),
    ([], 'DRY_RUN=true', {}),
    ([], 'DRY_RUN=True', {}),
    ([], 'DRY_RUN=1', {}),
    ([], 'DRY_RUN=yes', {}),
    ([], 'export DRY_RUN="TRUE"', {}),
    ([], 'FOO=1 DRY_RUN=true', {}),
    ([], 'FOO=1;DRY_RUN=true', {}),
    ([], 'DRY_RUN=true', {'DRY_RUN': 'false'}),
    ([], '', {'DRY_RUN': 'true'}),
    ([], '', {'DRY_RUN': 'True'}),
    ([], '', {'DRY_RUN': '1'}),
    ([], 'DRY_RUN=false', {'DRY_RUN': 'TRUE'}),
]
REAL_RUNS = [
    ('', {}),
    ('DRY_RUN=', {}),
    ('DRY_RUN=false', {}),
    ('DRY_RUN=0', {}),
    ('# DRY_RUN=true', {}),
    ('OLD_DRY_RUN=true', {}),
    ('', {'DRY_RUN': ''}),
    ('', {'DRY_RUN': 'false'}),
]


def start_script(vendor, folder, *switches, line='', **settings):
    """Runs the script with one more line in its .env, and returns the run and the calls of the migrator."""
    shutil.copytree(os.path.join(REPO_ROOT, 'shared'), folder / 'shared', ignore=shutil.ignore_patterns('*.py*', 'tests'))
    home = folder / vendor
    (home / 'venv' / 'bin').mkdir(parents=True)
    (home / 'venv' / 'bin' / 'activate').touch()
    shutil.copy(SCRIPTS[vendor], home)
    (home / 'functions').write_text(FUNCTIONS)
    (home / '.env').write_text(''.join(f'{name}=work\n' for name in SETTINGS) + line + '\n')
    run = subprocess.run(
        ['bash', 'migrate.sh', *switches], cwd=home, input=ANSWERS.get(vendor, ''), capture_output=True, text=True,
        env={**os.environ, 'BASH_ENV': 'functions', 'CONFIG_FILE': '.env', **settings}, timeout=60,
    )
    calls = home / 'calls'
    return run, calls.read_text().splitlines() if calls.exists() else []


def call(*args, **settings):
    """The one call of the migrator, in a run of the script that ends well."""
    run, calls = start_script(*args, **settings)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert len(calls) == 1
    return calls[0].split()


def test_the_scripts_are_found():
    assert set(MIGRATORS) - set(STARTED_BY_SCRIPT) == {'typeform'}


@pytest.mark.parametrize('vendor', ['process-street', 'rocketlane'])
@pytest.mark.parametrize('code', [0, 1])
def test_a_script_says_success_only_when_the_migration_did(vendor, code, tmp_path):
    run, calls = start_script(vendor, tmp_path, ENDS_WITH=str(code))
    assert len(calls) == 1
    assert run.returncode == code
    assert ('completed successfully' in run.stdout) == (code == 0)


@pytest.mark.parametrize('vendor', STARTED_BY_SCRIPT)
class TestStartScript:

    @pytest.mark.parametrize('line, settings', [
        ('', {}),
        ('INVITE_MISSING_MEMBERS=true', {}),
        ('', {'INVITE_MISSING_MEMBERS': 'true'}),
    ])
    def test_invites_only_when_the_switch_is_typed(self, vendor, line, settings, tmp_path):
        assert SWITCH not in call(vendor, tmp_path, line=line, **settings)

    @pytest.mark.parametrize('line, settings', REAL_RUNS)
    def test_hands_the_typed_switch_on(self, vendor, line, settings, tmp_path):
        handed_on = call(vendor, tmp_path, SWITCH, line=line, **settings)
        assert handed_on.count(SWITCH) == 1
        assert '--dry-run' not in handed_on

    @pytest.mark.parametrize('switches, line, settings', DRY_RUNS)
    def test_a_dry_run_stays_one(self, vendor, switches, line, settings, tmp_path):
        assert '--dry-run' in call(vendor, tmp_path, SWITCH, *switches, line=line, **settings)

    @pytest.mark.parametrize('line', ['DRY_RUN_SWITCH=', f'INVITE_SWITCH={SWITCH}'])
    def test_the_env_file_cannot_change_a_switch(self, vendor, line, tmp_path):
        _, calls = start_script(vendor, tmp_path, '--dry-run', line=line)
        # rocketlane's script doesn't load the file and goes on. The others stop at this line.
        assert all('--dry-run' in handed_on and SWITCH not in handed_on for handed_on in calls)

    def test_a_report_stays_one(self, vendor, tmp_path):
        if vendor == 'monday':
            pytest.skip('its report is a choice in the menu')
        assert '--report-only' in call(vendor, tmp_path, SWITCH, '--report-only', line='REPORT_ONLY=false')


def test_kissflow_has_a_short_switch_for_a_dry_run(tmp_path):
    assert '--dry-run' in call('kissflow', tmp_path, SWITCH, '-d')


@pytest.mark.parametrize('switch', ['-c', '--config'])
def test_kissflow_reads_the_file_that_was_typed(switch, tmp_path):
    other = tmp_path / 'other.env'
    other.write_text('DRY_RUN=true\n')
    settings = dict.fromkeys(SETTINGS, 'work')
    assert '--dry-run' in call('kissflow', tmp_path, SWITCH, switch, str(other), **settings)
