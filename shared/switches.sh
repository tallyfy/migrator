# The two switches that decide whether a migrate.sh may send invitations.
# A script calls this before it loads its .env:
#
#   source "$SCRIPT_DIR/../shared/switches.sh"
#   read_switches .env "$@"
#
# DRY_RUN_SWITCH is --dry-run when that was typed, or when DRY_RUN is true, 1 or yes in
# the environment or in the .env, in any letter case. One of them is enough.
# INVITE_SWITCH is --invite-missing-members only when that was typed.
# Otherwise they are empty. Both are readonly, so a line in the .env can't change them.
read_switches() {
    local env_file=$1 typed
    shift
    DRY_RUN_SWITCH=""
    INVITE_SWITCH=""

    for typed in "$@"; do
        case $typed in
            -d|--dry-run) DRY_RUN_SWITCH="--dry-run" ;;
            --invite-missing-members) INVITE_SWITCH="--invite-missing-members" ;;
        esac
    done

    if { echo "DRY_RUN=${DRY_RUN:-}"; cat "$env_file" 2>/dev/null; } |
        grep -qiE "^[[:space:]]*(export[[:space:]]+)?DRY_RUN[[:space:]]*=[[:space:]\"']*(true|1|yes)([^[:alnum:]_]|\$)"; then
        DRY_RUN_SWITCH="--dry-run"
    fi

    readonly DRY_RUN_SWITCH INVITE_SWITCH
}
