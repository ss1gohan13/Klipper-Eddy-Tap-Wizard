#!/usr/bin/env bash
#
# Klipper Eddy Tap Wizard Installer
#
# Migration, template rendering and verification live in scripts/install_eddy.py.
# Install / Repair stages all configuration edits before one confirmation.
#
# Expected repository files:
#   printer_data/config/templates/eddy.cfg.template
#   printer_data/config/templates/eddy_clear_calibration.cfg.template
#   printer_data/config/eddy_macros.cfg
#   printer_data/config/eddy_setup_wizard.cfg
#   scripts/clear_eddy_calibration.py
#   klipper/klippy/extras/gcode_shell_command.py
#
set -Eeuo pipefail

PROJECT_NAME="Klipper Eddy Tap Wizard"
PROJECT_SLUG="klipper-eddy-tap-wizard"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="${SCRIPT_DIR}/$(basename -- "${BASH_SOURCE[0]}")"

HOME_DIR="${HOME}"
PRINTER_DATA_DIR="${PRINTER_DATA_DIR:-${HOME_DIR}/printer_data}"
CONFIG_DIR="${CONFIG_DIR:-${PRINTER_DATA_DIR}/config}"
KLIPPER_DIR="${KLIPPER_DIR:-${HOME_DIR}/klipper}"
KLIPPER_EXTRAS_DIR="${KLIPPER_EXTRAS_DIR:-${KLIPPER_DIR}/klippy/extras}"
PRINTER_CFG="${CONFIG_DIR}/printer.cfg"

# Repository sources
SRC_MACROS="${SCRIPT_DIR}/printer_data/config/eddy_macros.cfg"
SRC_WIZARD="${SCRIPT_DIR}/printer_data/config/eddy_setup_wizard.cfg"
SRC_TEMPLATE="${SCRIPT_DIR}/printer_data/config/templates/eddy.cfg.template"
SRC_CLEAR_TEMPLATE="${SCRIPT_DIR}/printer_data/config/templates/eddy_clear_calibration.cfg.template"
SRC_CLEAR_SCRIPT="${SCRIPT_DIR}/scripts/clear_eddy_calibration.py"
SRC_GCODE_SHELL_COMMAND="${SCRIPT_DIR}/klipper/klippy/extras/gcode_shell_command.py"

# Canonical destination - there is no alternate layout.
EDDY_DIR="${CONFIG_DIR}/eddy"
DST_EDDY="${EDDY_DIR}/eddy.cfg"
DST_MACROS="${EDDY_DIR}/eddy_macros.cfg"
DST_WIZARD="${EDDY_DIR}/eddy_setup_wizard.cfg"
DST_CLEAR="${EDDY_DIR}/eddy_clear_calibration.cfg"

DST_GCODE_SHELL_COMMAND="${KLIPPER_EXTRAS_DIR}/gcode_shell_command.py"

STATE_DIR="${XDG_CONFIG_HOME:-${HOME_DIR}/.config}/${PROJECT_SLUG}"
GCODE_SHELL_HASH_FILE="${STATE_DIR}/gcode_shell_command.installed.sha256"


TIMESTAMP="$(date '+%Y%m%d_%H%M%S')"
BACKUP_ROOT="${CONFIG_DIR}/eddy_wizard_backups"
BACKUP_DIR="${BACKUP_ROOT}/${TIMESTAMP}"
BACKUP_CREATED=0

AUTO_YES=0
DO_UPDATE=0
DETECT_ONLY=0
DETECT_ONLY_FROM_MENU=0
UNINSTALL_WIZARD=0
FULL_UNINSTALL=0
AFTER_PULL="${EDDY_WIZARD_AFTER_PULL:-0}"

# User-selected physical machine layout. This is setup context, not a change
# to Klipper's [printer] kinematics or proof of independently driven Z motors.
MACHINE_TYPE="unspecified"
MACHINE_LABEL="Not selected"

PREVIEW=0
SHOW_DIFF=0

# Populated by discovery.
declare -a ACTIVE_CFG_FILES=()
declare -A ACTIVE_CFG_SEEN=()
declare -a ALL_CFG_FILES=()
declare -a MISSING_INCLUDE_RECORDS=()
declare -a ACTIVE_NATIVE_PROBE_RECORDS=()
declare -a ACTIVE_EDDY_NG_RECORDS=()
declare -a INACTIVE_EDDY_FILES=()
declare -a HISTORICAL_CFG_FILES=()
declare -a BTT_STYLE_FILES=()

EDDY_STATE="none"
NATIVE_PROBE_FILE=""
NATIVE_PROBE_SECTION=""
NATIVE_PROBE_NAME=""

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

if [[ -t 1 ]]; then
    RED=$'\033[1;31m'
    GREEN=$'\033[1;32m'
    YELLOW=$'\033[1;33m'
    BLUE=$'\033[1;34m'
    BOLD=$'\033[1m'
    RESET=$'\033[0m'
else
    RED=""
    GREEN=""
    YELLOW=""
    BLUE=""
    BOLD=""
    RESET=""
fi

clear_screen() {
    # Keep interactive SSH/terminal runs clean without emitting ANSI control
    # sequences into redirected output or non-interactive logs.
    if [[ -t 1 ]]; then
        printf '\033[2J\033[3J\033[H'
    fi
}

info()  { printf '%s[INFO]%s %s\n' "${BLUE}" "${RESET}" "$*"; }
ok()    { printf '%s[ OK ]%s %s\n' "${GREEN}" "${RESET}" "$*"; }
warn()  { printf '%s[WARN]%s %s\n' "${YELLOW}" "${RESET}" "$*"; }
error() { printf '%s[FAIL]%s %s\n' "${RED}" "${RESET}" "$*" >&2; }
die()   { error "$*"; exit 1; }

trim() {
    local value="$1"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    printf '%s' "${value}"
}

ANSWER=""

ask_yes_no() {
    local prompt="$1"
    local default="${2:-y}"
    local answer

    if [[ "${AUTO_YES}" -eq 1 ]]; then
        printf '%s [auto: yes]\n' "${prompt}"
        return 0
    fi

    if [[ ! -t 0 ]]; then
        [[ "${default}" == "y" ]]
        return
    fi

    if [[ "${default}" == "y" ]]; then
        read -r -p "${prompt} [Y/n] " answer || true
        answer="${answer:-y}"
    else
        read -r -p "${prompt} [y/N] " answer || true
        answer="${answer:-n}"
    fi

    [[ "${answer}" =~ ^[Yy]([Ee][Ss])?$ ]]
}

ask_choice() {
    local prompt="$1"
    local default="$2"
    local min="$3"
    local max="$4"
    local value

    while true; do
        read -r -p "${prompt} [${default}]: " value || true
        value="${value:-${default}}"
        if [[ "${value}" =~ ^[0-9]+$ ]] && (( value >= min && value <= max )); then
            ANSWER="${value}"
            return 0
        fi
        warn "Enter a number from ${min} to ${max}."
    done
}

usage() {
    cat <<'EOF'
Klipper Eddy Tap Wizard Installer

Usage:
  ./install.sh
  ./install.sh --update
  ./install.sh --detect-only
  ./install.sh --preview [--diff]
  ./install.sh --uninstall
  ./install.sh --uninstall-wizard
  ./install.sh --uninstall-all
  ./install.sh --yes

Canonical installed layout:
  ~/printer_data/config/eddy/
    eddy.cfg
    eddy_macros.cfg
    eddy_setup_wizard.cfg
    eddy_clear_calibration.cfg

Options:
  --update                  Fast-forward the currently checked-out Wizard branch, then rerun.
  --preview                 Summarize changes without writing or restarting.
  --diff                    Include the full configuration diff with --preview.
  --detect-only             Scan active and inactive config files without modifying them.
  --uninstall               Remove Wizard integration while preserving user Eddy config.
  -y, --yes                 Accept routine changes. Customized macros require manual approval.
  -h, --help                Show this help.

Fresh configuration generation remains interactive because hardware connection,
I2C identity, probe-offset, and geometry information cannot be safely guessed.
EOF
}

select_machine_type() {
    # Detection, uninstall and ordinary updates must not become interactive
    # hardware setup sessions. Unattended repair never guesses the layout.
    if (( DETECT_ONLY || UNINSTALL_WIZARD || FULL_UNINSTALL || DO_UPDATE || AFTER_PULL )); then
        return 0
    fi
    if [[ "${AUTO_YES}" -eq 1 || ! -t 0 ]]; then
        info "Machine type not selected in unattended mode; existing configuration will be used."
        return 0
    fi

    printf '\n%sMachine type%s\n' "${BOLD}" "${RESET}"
    printf '%s\n' 'Select the physical layout of your printer.'
    printf '  1) Bed-slinger\n'
    printf '  2) CoreXY\n'
    printf '  3) CoreXZ\n'
    printf '  4) Other / not sure\n'
    # Do not silently assume a bed-slinger when Enter is pressed.
    ask_choice "Machine type" "4" "1" "4"
    case "${ANSWER}" in
        1) MACHINE_TYPE="bed_slinger"; MACHINE_LABEL="Bed-slinger" ;;
        2) MACHINE_TYPE="corexy"; MACHINE_LABEL="CoreXY" ;;
        3) MACHINE_TYPE="corexz"; MACHINE_LABEL="CoreXZ" ;;
        4) MACHINE_TYPE="other"; MACHINE_LABEL="Other / not sure" ;;
    esac
    ok "Selected machine type: ${MACHINE_LABEL}"
    info "Existing Klipper kinematics are preserved. Leveling also depends on the actual Z motor arrangement."
}

# ---------------------------------------------------------------------------
# Arguments / menu
# ---------------------------------------------------------------------------

while [[ $# -gt 0 ]]; do
    case "$1" in
        --update) DO_UPDATE=1; shift ;;
        --preview) PREVIEW=1; shift ;;
        --diff) SHOW_DIFF=1; shift ;;
        --detect-only) DETECT_ONLY=1; shift ;;

        --uninstall|--uninstall-wizard)
            UNINSTALL_WIZARD=1
            shift
            ;;

        --uninstall-all)
            FULL_UNINSTALL=1
            shift
            ;;

        -y|--yes) AUTO_YES=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1" ;;
    esac
done

(( ! SHOW_DIFF || PREVIEW )) || die "--diff requires --preview."

selected_actions=$(( \
        DO_UPDATE
        + DETECT_ONLY
        + PREVIEW
        + UNINSTALL_WIZARD
        + FULL_UNINSTALL
    ))

(( selected_actions <= 1 )) \
    || die "--update, --preview, --detect-only, --uninstall-wizard, and --uninstall-all are mutually exclusive."

if [[ "${AFTER_PULL}" -ne 1 \
   && "$PREVIEW" -eq 0 \
   && "${DO_UPDATE}" -eq 0 \
   && "${DETECT_ONLY}" -eq 0 \
   && "${UNINSTALL_WIZARD}" -eq 0 \
   && "${FULL_UNINSTALL}" -eq 0 ]]; then
    clear_screen

	printf '\n%sChoose action%s\n' "${BOLD}" "${RESET}"
	printf '%s\n' "------------------------------------------------------------"
	printf '  1) Install / Repair\n'
	printf '  2) Update Eddy Wizard\n'
	printf '  3) Uninstall Wizard Only\n'
	printf '  4) Full Eddy Uninstall\n'
	printf '  5) Detect only\n'
	printf '  6) Exit\n'

	ask_choice "Action" "1" "1" "6"

	case "${ANSWER}" in
		1) ;;
		2) DO_UPDATE=1 ;;
		3) UNINSTALL_WIZARD=1 ;;
		4) FULL_UNINSTALL=1 ;;
		5)
			DETECT_ONLY=1
			DETECT_ONLY_FROM_MENU=1
			;;
		6)
			clear_screen
			printf '%s\n' "Exiting Klipper Eddy Tap Wizard."
			exit 0
			;;
	esac
fi

# ---------------------------------------------------------------------------
# Prerequisites
# ---------------------------------------------------------------------------

clear_screen

printf '\n%s%s Installer%s\n' "${BOLD}" "${PROJECT_NAME}" "${RESET}"
printf '%s\n\n' "------------------------------------------------------------"

[[ -z "${SUDO_USER:-}" ]] \
    || die "Do not run install.sh with sudo. Run it as the normal Klipper user."

for cmd in git grep awk sed sha256sum readlink find mktemp python3; do
    command -v "${cmd}" >/dev/null 2>&1 || die "${cmd} is required."
done

[[ -d "${CONFIG_DIR}" ]] || die "Config directory not found: ${CONFIG_DIR}"
[[ -f "${PRINTER_CFG}" ]] || die "printer.cfg not found: ${PRINTER_CFG}"
[[ -d "${KLIPPER_DIR}/.git" ]] || die "Klipper Git repository not found: ${KLIPPER_DIR}"

if [[ "${DETECT_ONLY}" -eq 0 \
   && "${UNINSTALL_WIZARD}" -eq 0 \
   && "${FULL_UNINSTALL}" -eq 0 ]]; then
    [[ -d "${KLIPPER_EXTRAS_DIR}" ]] || die "Klipper extras directory not found: ${KLIPPER_EXTRAS_DIR}"
    for required in \
        "$SCRIPT_DIR/scripts/install_eddy.py" \
        "$SCRIPT_DIR/scripts/eddy_setup.py" \
        "$SCRIPT_DIR/scripts/eddy_config.py" \
        "$SCRIPT_DIR/scripts/eddy_dashboard.py" \
        "${SRC_MACROS}" \
        "${SRC_WIZARD}" \
        "${SRC_TEMPLATE}" \
        "${SRC_CLEAR_TEMPLATE}" \
        "${SRC_CLEAR_SCRIPT}" \
        "${SRC_GCODE_SHELL_COMMAND}"; do
        [[ -f "${required}" ]] || die "Repository file missing: ${required}"
    done
fi

# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------

perform_update() {
    local branch

    git -C "${SCRIPT_DIR}" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
        || die "Repository checkout is not a Git worktree: ${SCRIPT_DIR}"

    branch="$(git -C "${SCRIPT_DIR}" symbolic-ref --quiet --short HEAD || true)"
    [[ -n "${branch}" ]] || die "Cannot update from a detached HEAD."

    info "Updating branch: ${branch}"
    git -C "${SCRIPT_DIR}" pull --ff-only \
        || die "Git update failed. Resolve local changes/divergence first."

    if [[ "${AUTO_YES}" -eq 1 ]]; then
        exec env EDDY_WIZARD_AFTER_PULL=1 "${SCRIPT_PATH}" --yes
    else
        exec env EDDY_WIZARD_AFTER_PULL=1 "${SCRIPT_PATH}"
    fi
}

if [[ "${DO_UPDATE}" -eq 1 && "${AFTER_PULL}" -ne 1 ]]; then
    perform_update
fi

# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------

ensure_backup_dir() {
    if [[ "${BACKUP_CREATED}" -eq 0 ]]; then
        mkdir -p "${BACKUP_DIR}"
        BACKUP_CREATED=1
    fi
}

backup_path() {
    local src="$1"
    local label="${2:-$(basename -- "${src}")}"

    [[ -e "${src}" || -L "${src}" ]] || return 0

    ensure_backup_dir
    if [[ -d "${src}" && ! -L "${src}" ]]; then
        cp -a -- "${src}" "${BACKUP_DIR}/${label}"
    else
        cp -a -- "${src}" "${BACKUP_DIR}/${label}"
    fi
    info "Backup: ${src} -> ${BACKUP_DIR}/${label}"
}

# ---------------------------------------------------------------------------
# Active config-tree discovery
# ---------------------------------------------------------------------------

resolve_path() {
    readlink -f -- "$1" 2>/dev/null || printf '%s' "$1"
}

discover_cfg_file() {
    local file="$1"
    local abs_file
    local base_dir
    local line include_spec include_pattern
    local -a matches=()

    [[ -f "${file}" ]] || return 0
    abs_file="$(resolve_path "${file}")"

    [[ -z "${ACTIVE_CFG_SEEN[${abs_file}]:-}" ]] || return 0
    ACTIVE_CFG_SEEN["${abs_file}"]=1
    ACTIVE_CFG_FILES+=("${abs_file}")
    base_dir="$(dirname -- "${abs_file}")"

    while IFS= read -r line || [[ -n "${line}" ]]; do
        if [[ "${line}" =~ ^[[:space:]]*\[include[[:space:]]+([^]]+)\][[:space:]]*(#.*)?$ ]]; then
            include_spec="$(trim "${BASH_REMATCH[1]}")"
            if [[ "${include_spec}" = /* ]]; then
                include_pattern="${include_spec}"
            else
                include_pattern="${base_dir}/${include_spec}"
            fi

            matches=()
            mapfile -t matches < <(compgen -G "${include_pattern}" || true)

            if (( ${#matches[@]} == 0 )); then
                [[ "$include_spec" == *'*'* || "$include_spec" == *'?'* ]] && continue
                MISSING_INCLUDE_RECORDS+=("${abs_file}|${include_spec}")
                continue
            fi

            local match
            for match in "${matches[@]}"; do
                [[ -f "${match}" ]] && discover_cfg_file "${match}"
            done
        fi
    done < "${abs_file}"
}

rebuild_active_tree() {
    ACTIVE_CFG_FILES=()
    ACTIVE_CFG_SEEN=()
    MISSING_INCLUDE_RECORDS=()
    discover_cfg_file "${PRINTER_CFG}"
}

path_is_active() {
    local wanted

    wanted="$(resolve_path "$1")"
    [[ -n "${ACTIVE_CFG_SEEN[${wanted}]:-}" ]]
}

# ---------------------------------------------------------------------------
# Broad config-directory scan
# ---------------------------------------------------------------------------

scan_all_cfg_files() {
    local file
    local resolved
    declare -A seen=()

    ALL_CFG_FILES=()
    HISTORICAL_CFG_FILES=()

    printf '\n'
    start_scan_indicator "Scanning Klipper configuration files"

    for file in "${ACTIVE_CFG_FILES[@]}"; do
        resolved="$(resolve_path "${file}")"

        if [[ -z "${seen[${resolved}]:-}" ]]; then
            ALL_CFG_FILES+=("${resolved}")
            seen["${resolved}"]=1
        fi
    done

    while IFS= read -r file; do
        resolved="$(resolve_path "${file}")"

        if [[ -n "${seen[${resolved}]:-}" ]]; then
            continue
        fi

        if is_historical_backup_cfg "${resolved}"; then
            HISTORICAL_CFG_FILES+=("${resolved}")
            continue
        fi

        ALL_CFG_FILES+=("${resolved}")
        seen["${resolved}"]=1
    done < <(
        find "${CONFIG_DIR}" \
            -type f \
            -name '*.cfg' \
            ! -path "${BACKUP_ROOT}/*" \
            ! -path '*/.git/*' \
            -print 2>/dev/null |
        sort
    )

    stop_scan_indicator
    ok "Configuration scan complete."
}

is_historical_backup_cfg() {
    local file="$1"
    local base
    local rel

    base="$(basename -- "${file}")"
    rel="${file#${CONFIG_DIR}/}"

    # Klipper / Mainsail / Fluidd timestamped printer.cfg backups
    if [[ "${base}" =~ ^printer-[0-9]{8}_[0-9]{6}\.cfg$ ]]; then
        return 0
    fi

    # Common backup suffixes
    if [[ "${base}" =~ \.(bak|backup|old|orig)(\.cfg)?$ ]]; then
        return 0
    fi

    # Clearly archival directory components
	if [[ "/${rel}/" =~ /[^/]*(backup|backups|bkp|archive|archives)[^/]*/ ]]; then
		return 0
	fi

    # Wizard's own backups
    if [[ "${file}" == "${BACKUP_ROOT}/"* ]]; then
        return 0
    fi

    return 1
}

file_has_eddy_content() {
    local file="$1"

    grep -Eqi \
        '\[(probe_eddy_current|probe_eddy_ng|temperature_probe[[:space:]]+[^]]*eddy|mcu[[:space:]]+eddy|temperature_sensor[[:space:]]+[^]]*eddy)[^]]*\]|eddy[-_ ]ng|PROBE_EDDY|LDC_CALIBRATE|Eddy Tap Wizard' \
        "${file}" 2>/dev/null
}

is_btt_style_file() {
    local file="$1"

    # Modern BTT examples use native [probe_eddy_current], so BTT-style is
    # identified by the characteristic BTT helper/config signatures rather
    # than by probe name alone.
    grep -Eq '^[[:space:]]*\[probe_eddy_current[[:space:]]+btt_eddy\]' "${file}" 2>/dev/null \
        && grep -Eq 'PROBE_EDDY_CURRENT_CALIBRATE_AUTO|BTT_BED_MESH_CALIBRATE|variable_runtime_offset|SET_GCODE_OFFSET_ORIG' "${file}" 2>/dev/null
}

start_scan_indicator() {
    local message="$1"

    (
        while true; do
            printf '\r[INFO] %s.  ' "${message}"
            sleep 0.4
            printf '\r[INFO] %s.. ' "${message}"
            sleep 0.4
            printf '\r[INFO] %s...' "${message}"
            sleep 0.4
        done
    ) &

    SCAN_INDICATOR_PID=$!
}

stop_scan_indicator() {
    if [[ -n "${SCAN_INDICATOR_PID:-}" ]]; then
        kill "${SCAN_INDICATOR_PID}" 2>/dev/null || true
        wait "${SCAN_INDICATOR_PID}" 2>/dev/null || true
        unset SCAN_INDICATOR_PID
    fi

    printf '\r%-70s\r' ' '
}

scan_eddy_families() {
	start_scan_indicator "Analyzing ${#ALL_CFG_FILES[@]} configuration files for Eddy settings"
    local file
    local line
    local section
    local name
    local active

	ACTIVE_NATIVE_PROBE_RECORDS=()
	ACTIVE_EDDY_NG_RECORDS=()
	INACTIVE_EDDY_FILES=()
	BTT_STYLE_FILES=()

    for file in "${ALL_CFG_FILES[@]}"; do
        active=0
        path_is_active "${file}" && active=1

        # Ignore historical/backup configs only when they are inactive.
        # Active files are always inspected.

        if is_btt_style_file "${file}"; then
            BTT_STYLE_FILES+=("${file}")
        fi

        while IFS= read -r line; do
            section="$(printf '%s' "${line}" | sed -E 's/^[[:space:]]*\[([^]]+)\].*$/\1/')"
            name="${section#probe_eddy_current }"
            if [[ "${active}" -eq 1 ]]; then
                ACTIVE_NATIVE_PROBE_RECORDS+=("${file}|${section}|${name}")
            fi
        done < <(grep -E '^[[:space:]]*\[probe_eddy_current[[:space:]]+[^]]+\]' "${file}" 2>/dev/null || true)

        while IFS= read -r line; do
            section="$(printf '%s' "${line}" | sed -E 's/^[[:space:]]*\[([^]]+)\].*$/\1/')"
            name="${section#probe_eddy_ng }"
            if [[ "${active}" -eq 1 ]]; then
                ACTIVE_EDDY_NG_RECORDS+=("${file}|${section}|${name}")
            fi
        done < <(grep -E '^[[:space:]]*\[probe_eddy_ng[[:space:]]+[^]]+\]' "${file}" 2>/dev/null || true)

        if [[ "${active}" -eq 0 ]] && file_has_eddy_content "${file}"; then
            INACTIVE_EDDY_FILES+=("${file}")
        fi
    done

    if (( ${#ACTIVE_NATIVE_PROBE_RECORDS[@]} > 1 )); then
        EDDY_STATE="multiple_native"
    elif (( ${#ACTIVE_NATIVE_PROBE_RECORDS[@]} == 1 && ${#ACTIVE_EDDY_NG_RECORDS[@]} > 0 )); then
        EDDY_STATE="conflict"
    elif (( ${#ACTIVE_EDDY_NG_RECORDS[@]} > 1 )); then
        EDDY_STATE="multiple_ng"
    elif (( ${#ACTIVE_EDDY_NG_RECORDS[@]} == 1 )); then
        EDDY_STATE="eddy_ng"
    elif (( ${#ACTIVE_NATIVE_PROBE_RECORDS[@]} == 1 )); then
        EDDY_STATE="native"
        IFS='|' read -r NATIVE_PROBE_FILE NATIVE_PROBE_SECTION NATIVE_PROBE_NAME \
            <<< "${ACTIVE_NATIVE_PROBE_RECORDS[0]}"
    else
        EDDY_STATE="none"
    fi
	
	stop_scan_indicator
	ok "Eddy configuration analysis complete."
}

report_discovery() {
    printf '\n%sConfiguration discovery%s\n' "${BOLD}" "${RESET}"
    printf '%s\n' "------------------------------------------------------------"
    printf 'Active config files:          %d\n' "${#ACTIVE_CFG_FILES[@]}"
	printf 'Config files analyzed:        %d\n' "${#ALL_CFG_FILES[@]}"
	printf 'Historical backups ignored:   %d\n' "${#HISTORICAL_CFG_FILES[@]}"
	printf 'Active native Eddy probes:    %d\n' "${#ACTIVE_NATIVE_PROBE_RECORDS[@]}"
	printf 'Active Eddy-NG probes:        %d\n' "${#ACTIVE_EDDY_NG_RECORDS[@]}"
	printf 'Inactive Eddy candidates:     %d\n' "${#INACTIVE_EDDY_FILES[@]}"
	printf 'Classification:               %s\n' "${EDDY_STATE}"

    if (( ${#MISSING_INCLUDE_RECORDS[@]} > 0 )); then
        warn "Missing include targets were found in the active config tree:"
        local record file spec
        for record in "${MISSING_INCLUDE_RECORDS[@]}"; do
            IFS='|' read -r file spec <<< "${record}"
            printf '  %s -> [include %s]\n' "${file}" "${spec}"
        done
    fi

    if (( ${#INACTIVE_EDDY_FILES[@]} > 0 )); then
        info "Inactive Eddy migration candidates were found:"
        local file
        for file in "${INACTIVE_EDDY_FILES[@]}"; do
            printf '  %s\n' "${file}"
        done
    fi
}

# ---------------------------------------------------------------------------
# Config-section parsing/editing helpers
# ---------------------------------------------------------------------------

section_record_for_active_name() {
    local target="$1"
    local file
    local result

    for file in "${ACTIVE_CFG_FILES[@]}"; do
        result="$(
            python3 - "${file}" "${target}" <<'PY'
import re, sys
path, target = sys.argv[1], sys.argv[2]
rx = re.compile(r'^\s*\[([^\]]+)\]\s*(?:#.*)?$')
with open(path, encoding='utf-8') as f:
    for lineno, line in enumerate(f, 1):
        m = rx.match(line.rstrip('\n'))
        if m and m.group(1).strip().lower() == target.lower():
            print(f"{path}|{lineno}|{m.group(1).strip()}")
            break
PY
        )"
        [[ -n "${result}" ]] && { printf '%s\n' "${result}"; return 0; }
    done
    return 1
}

handle_non_native_family() {
    case "${EDDY_STATE}" in
        eddy_ng)
            printf '\n%sEddy-NG migration candidate detected%s\n' "${BOLD}" "${RESET}"
            printf 'Source:\n'
            local record file section name
            record="${ACTIVE_EDDY_NG_RECORDS[0]}"
            IFS='|' read -r file section name <<< "${record}"
            printf '  %s\n  [%s]\n' "${file}" "${section}"
            printf '\nThe installer can identify this configuration, but automatic conversion\n'
            printf 'of Eddy-NG implementation-specific tap/homing/calibration settings is\n'
            printf 'intentionally not guessed.\n\n'
            printf 'Portable values that may be reused manually include MCU transport,\n'
            printf 'probe X/Y offsets, bed_mesh geometry, and zero_reference_position.\n'
            die "Eddy-NG conversion map must be explicitly defined before automatic migration is enabled."
            ;;
        conflict)
            die "Both native Eddy and Eddy-NG are active. Resolve the conflict before migration."
            ;;
        multiple_native)
            die "Multiple active native Eddy probes detected. The Wizard cannot choose one safely."
            ;;
        multiple_ng)
            die "Multiple active Eddy-NG probes detected. The Wizard cannot choose one safely."
            ;;
    esac

    if (( ${#BTT_STYLE_FILES[@]} > 0 )); then
        warn "BTT/Rappetor-style helper macros were detected."
        info "The underlying [probe_eddy_current] may already be mainline-native."
        info "The native hardware section can be normalized, but obsolete BTT helper macros are not deleted automatically."
    fi
}

# ---------------------------------------------------------------------------
# Restart used by Wizard-only uninstall
# ---------------------------------------------------------------------------

restart_klipper() {
    command -v systemctl >/dev/null 2>&1 \
        || die "systemctl not found; restart Klipper manually."

    info "Restarting Klipper..."
    sudo systemctl restart klipper \
        || die "Klipper restart failed. Review the configuration before retrying."
    ok "Klipper restarted."
}

# ---------------------------------------------------------------------------
# Uninstall
# ---------------------------------------------------------------------------

remove_expected_symlink() {
    local path="$1"
    local source="$2"

    [[ -L "${path}" ]] || return 0
    [[ "$(readlink -f -- "${path}" 2>/dev/null || true)" == "$(readlink -f -- "${source}")" ]] \
        || { warn "Foreign symlink preserved: ${path}"; return 0; }

    backup_path "${path}" "$(basename -- "${path}").before_uninstall"
    rm -f -- "${path}"
    ok "Removed Wizard symlink: ${path}"
}

remove_managed_cfg() {
    local path="$1"
    local source="${2:-}"
    local name record recorded_hash current_hash
    name="$(basename -- "${path}" .cfg)"
    record="${STATE_DIR}/${name}.installed.sha256"

    if [[ -L "${path}" ]]; then
        if [[ -n "${source}" ]]; then
            remove_expected_symlink "${path}" "${source}"
        else
            warn "Symlink preserved: ${path}"
        fi
        return 0
    fi
    [[ -f "${path}" ]] || return 0
    if [[ ! -f "${record}" ]]; then
        warn "Cannot prove ownership of ${path}. Preserving it."
        return 0
    fi
    recorded_hash="$(tr -d '[:space:]' < "${record}")"
    current_hash="$(sha256sum "${path}" | awk '{print $1}')"
    if [[ -n "${recorded_hash}" && "${recorded_hash}" == "${current_hash}" ]]; then
        backup_path "${path}" "${name}.cfg.before_uninstall"
        rm -f -- "${path}" "${record}"
        ok "Removed Wizard-managed ${name}.cfg."
    else
        warn "Preserving user-modified file: ${path}"
    fi
}

	uninstall_wizard_only() {
		printf '\n%sUninstall Wizard Only%s\n' "${BOLD}" "${RESET}"
		printf '%s\n' "------------------------------------------------------------"
		printf '%s\n' "This removes the Eddy Tap Wizard integration while keeping"
		printf '%s\n' "your native Eddy configuration active."
		printf '\n'
		printf '%s\n' "This will:"
		printf '%s\n' "  - Remove Wizard macro/setup/clear-calibration integration"
		printf '%s\n' "  - Keep eddy/eddy.cfg"
		printf '%s\n' "  - Keep the active [include eddy/eddy.cfg]"
		printf '%s\n' "  - Keep Eddy hardware configuration and saved calibration"
		printf '\n'

		ask_yes_no "Uninstall the Eddy Tap Wizard only?" "n" || exit 0


		if [[ -f "${DST_EDDY}" ]]; then
			backup_path "${DST_EDDY}" "eddy.cfg.before_wizard_uninstall"

			sed -i -E \
				-e '/^[[:space:]]*\[include[[:space:]]+eddy_setup_wizard\.cfg\][[:space:]]*(#.*)?$/d' \
				-e '/^[[:space:]]*\[include[[:space:]]+eddy_macros\.cfg\][[:space:]]*(#.*)?$/d' \
				-e '/^[[:space:]]*\[include[[:space:]]+eddy_clear_calibration\.cfg\][[:space:]]*(#.*)?$/d' \
				"${DST_EDDY}"
		fi

		remove_managed_cfg "${DST_MACROS}" "${SRC_MACROS}"
		remove_managed_cfg "${DST_WIZARD}" "${SRC_WIZARD}"

		remove_managed_cfg "${DST_CLEAR}"


		rm -f -- \
			"${GCODE_SHELL_HASH_FILE}" \
			2>/dev/null || true

		rebuild_active_tree

		path_is_active "${DST_EDDY}" \
			|| die "Wizard uninstall removed Eddy from the active config tree unexpectedly."

		restart_klipper

		ok "Wizard integration removed."
		ok "Native Eddy configuration remains active."

		[[ "${BACKUP_CREATED}" -eq 1 ]] \
			&& info "Backups: ${BACKUP_DIR}"

		exit 0
	}

full_uninstall_eddy() {
    local workdir plan_file restore_bundle new_printer
    local probe_name="" eddy_mcu=""
    local section file record
    local -a restore_sections=()
    local -a unknown_sections=()
    local -a unknown_entries=()
    local -a duplicate_records=()

    printf '\n%sFull Eddy Uninstall%s\n' "${BOLD}" "${RESET}"
    printf '%s\n' "------------------------------------------------------------"
    printf '%s\n' "This removes the Eddy Tap Wizard and the canonical Eddy configuration."
    printf '%s\n' "General printer sections currently stored in eddy/eddy.cfg will be"
    printf '%s\n' "restored to printer.cfg before the Eddy directory is removed."
    printf '\n'
    printf '%s\n' "This will:"
    printf '%s\n' "  - Back up printer.cfg"
    printf '%s\n' "  - Back up the complete eddy/ directory"
    printf '%s\n' "  - Restore portable printer sections from eddy/eddy.cfg"
    printf '%s\n' "  - Remove Eddy/Wizard include references from printer.cfg"
    printf '%s\n' "  - Remove the complete eddy/ directory"
    printf '%s\n' "  - Preserve gcode_shell_command.py"
    printf '%s\n' "  - NOT restart Klipper automatically"
    printf '\n'
    warn "If Eddy is your Z endstop/probe, configure a replacement before restarting Klipper."
    printf '\n'

    ask_yes_no "Perform a Full Eddy Uninstall?" "n" || exit 0

    [[ -d "${EDDY_DIR}" ]] \
        || die "Canonical Eddy directory not found: ${EDDY_DIR}"
    [[ -f "${DST_EDDY}" ]] \
        || die "Canonical Eddy configuration not found: ${DST_EDDY}"

    # Full uninstall removes the entire canonical directory. Refuse to silently
    # delete files that are not part of the known Wizard layout.
    mapfile -t unknown_entries < <(
        find "${EDDY_DIR}" -mindepth 1 -maxdepth 1 -printf '%f\n' 2>/dev/null \
            | awk '
                $0 != "eddy.cfg" &&
                $0 != "eddy_macros.cfg" &&
                $0 != "eddy_setup_wizard.cfg" &&
                $0 != "eddy_clear_calibration.cfg" { print }
            '
    )

    if (( ${#unknown_entries[@]} > 0 )); then
        error "Full uninstall found files in ${EDDY_DIR} that are not part of the canonical Wizard layout:"
        for file in "${unknown_entries[@]}"; do
            printf '  %s/%s\n' "${EDDY_DIR}" "${file}" >&2
        done
        die "Review or move these files before retrying Full Eddy Uninstall. Nothing was changed."
    fi

    workdir="$(mktemp -d)"
    plan_file="${workdir}/plan"
    restore_bundle="${workdir}/restore.cfg"
    new_printer="${workdir}/printer.cfg"

    # Read-only preflight. Classify every active section in eddy.cfg and build
    # a bundle containing only sections that are safe to restore to printer.cfg.
    if ! python3 - "${DST_EDDY}" "${plan_file}" "${restore_bundle}" <<'PY'
import re
import sys

source, plan_path, restore_path = sys.argv[1:]

with open(source, encoding="utf-8") as f:
    lines = f.readlines()

header_rx = re.compile(r'^\s*\[([^\]]+)\]\s*(?:#.*)?$', re.IGNORECASE)
banner_rx = re.compile(r'^\s*#{20,}\s*$')
option_rx_cache = {}

sections = []
for index, line in enumerate(lines):
    match = header_rx.match(line.rstrip("\n"))
    if match:
        sections.append({
            "name": match.group(1).strip(),
            "start": index,
            "end": len(lines),
        })

for i, section in enumerate(sections):
    if i + 1 < len(sections):
        section["end"] = sections[i + 1]["start"]


def option(section, name):
    key = name.lower()
    rx = option_rx_cache.get(key)
    if rx is None:
        rx = re.compile(
            r'^\s*' + re.escape(name) + r'\s*:\s*(.*?)\s*(?:#.*)?$',
            re.IGNORECASE,
        )
        option_rx_cache[key] = rx
    for line in lines[section["start"] + 1:section["end"]]:
        match = rx.match(line.rstrip("\n"))
        if match:
            return match.group(1).strip()
    return ""

probe_sections = [
    section for section in sections
    if section["name"].lower().startswith("probe_eddy_current ")
]

if len(probe_sections) != 1:
    print(
        "Full uninstall requires exactly one active [probe_eddy_current ...] "
        f"section in {source}; found {len(probe_sections)}.",
        file=sys.stderr,
    )
    raise SystemExit(2)

probe_section = probe_sections[0]
probe_name = probe_section["name"].split(None, 1)[1].strip()
eddy_mcu = option(probe_section, "i2c_mcu")

if not eddy_mcu:
    print(
        f"Unable to determine i2c_mcu from [{probe_section['name']}].",
        file=sys.stderr,
    )
    raise SystemExit(2)

restore_names = {
    "bed_mesh",
    "bed_screws",
    "screws_tilt_adjust",
    "safe_z_home",
    "homing_override",
    "z_tilt",
    "quad_gantry_level",
    "save_variables",
}

wizard_includes = {
    "eddy_setup_wizard.cfg",
    "eddy_macros.cfg",
    "eddy_clear_calibration.cfg",
}

probe_key = f"probe_eddy_current {probe_name}".lower()
temp_probe_key = f"temperature_probe {probe_name}".lower()
mcu_key = f"mcu {eddy_mcu}".lower()

# A native Eddy/Duo normally owns its dedicated MCU, but Eddy Coil references
# an existing printer/toolboard MCU.  If the referenced MCU name is not
# clearly Eddy-owned, preserve it during Full Eddy Uninstall instead of
# risking deletion of a shared toolboard configuration.
mcu_name_lower = eddy_mcu.lower()
mcu_is_clearly_eddy_owned = "eddy" in mcu_name_lower

plan = []
restore_sections = []

for section in sections:
    name = section["name"]
    lower = name.lower()
    classification = None

    if lower in restore_names:
        classification = "RESTORE"
        restore_sections.append(section)

    elif lower.startswith("include "):
        include_spec = name.split(None, 1)[1].strip()
        if include_spec in wizard_includes:
            classification = "EDDY"
        else:
            classification = "UNKNOWN"

    elif lower == probe_key:
        classification = "EDDY"

    elif lower == temp_probe_key:
        classification = "EDDY"

    elif lower == mcu_key:
        if mcu_is_clearly_eddy_owned:
            classification = "EDDY"
        else:
            classification = "RESTORE"
            restore_sections.append(section)

    elif lower.startswith("temperature_sensor "):
        sensor_mcu = option(section, "sensor_mcu")
        if sensor_mcu.lower() == eddy_mcu.lower():
            if mcu_is_clearly_eddy_owned:
                classification = "EDDY"
            else:
                classification = "RESTORE"
                restore_sections.append(section)
        else:
            classification = "UNKNOWN"

    else:
        classification = "UNKNOWN"

    plan.append((classification, name))

with open(plan_path, "w", encoding="utf-8") as f:
    f.write(f"PROBE|{probe_name}\n")
    f.write(f"MCU|{eddy_mcu}\n")
    for classification, name in plan:
        f.write(f"{classification}|{name}\n")

with open(restore_path, "w", encoding="utf-8") as out:
    for section in restore_sections:
        end = section["end"]

        # Canonical eddy.cfg uses large comment banners between optional
        # template blocks. Do not drag the following commented example into
        # the section being restored.
        for index in range(section["start"] + 1, end):
            if banner_rx.match(lines[index].rstrip("\n")):
                end = index
                break

        chunk = lines[section["start"]:end]
        while chunk and not chunk[-1].strip():
            chunk.pop()

        if chunk:
            out.writelines(chunk)
            out.write("\n\n")
PY
    then
        rm -rf -- "${workdir}"
        die "Unable to build a safe Full Eddy Uninstall plan. Nothing was changed."
    fi

    probe_name="$(awk -F'|' '$1 == "PROBE" {print $2; exit}' "${plan_file}")"
    eddy_mcu="$(awk -F'|' '$1 == "MCU" {print $2; exit}' "${plan_file}")"
    mapfile -t restore_sections < <(awk -F'|' '$1 == "RESTORE" {print $2}' "${plan_file}")
    mapfile -t unknown_sections < <(awk -F'|' '$1 == "UNKNOWN" {print $2}' "${plan_file}")

    if (( ${#unknown_sections[@]} > 0 )); then
        error "Full uninstall found active sections/includes in eddy.cfg that are not proven Eddy-specific"
        error "and are not in the safe printer-section restoration list:"
        for section in "${unknown_sections[@]}"; do
            printf '  [%s]\n' "${section}" >&2
        done
        rm -rf -- "${workdir}"
        die "Review these entries before retrying Full Eddy Uninstall. Nothing was changed."
    fi

    # Read-only duplicate preflight. A restorable section may not already be
    # active anywhere outside the canonical eddy.cfg.
    for section in "${restore_sections[@]}"; do
        duplicate_records=()

        for file in "${ACTIVE_CFG_FILES[@]}"; do
            [[ "$(resolve_path "${file}")" == "$(resolve_path "${DST_EDDY}")" ]] && continue

            if grep -Eqi "^[[:space:]]*\\[${section}\\][[:space:]]*(#.*)?$" "${file}" 2>/dev/null; then
                duplicate_records+=("${file}")
            fi
        done

        if (( ${#duplicate_records[@]} > 0 )); then
            error "Cannot restore [${section}] to printer.cfg because an active copy already exists:"
            for file in "${duplicate_records[@]}"; do
                printf '  %s [%s]\n' "${file}" "${section}" >&2
            done
            rm -rf -- "${workdir}"
            die "Resolve the duplicate before retrying Full Eddy Uninstall. Nothing was changed."
        fi
    done

    # Build the desired printer.cfg completely in temporary storage before
    # modifying the user's configuration.
    if ! python3 - "${PRINTER_CFG}" "${EDDY_DIR}" "${restore_bundle}" "${new_printer}" <<'PY'
import os
import re
import sys

printer, eddy_dir, restore_bundle, output = sys.argv[1:]

with open(printer, encoding="utf-8") as f:
    lines = f.readlines()

marker_start = "# >>> Klipper Eddy Tap Wizard >>>"
marker_end = "# <<< Klipper Eddy Tap Wizard <<<"
start_markers = [
    i for i, line in enumerate(lines)
    if line.strip() == marker_start
]

end_markers = [
    i for i, line in enumerate(lines)
    if line.strip() == marker_end
]

if len(start_markers) != len(end_markers):
    print(
        "Malformed Klipper Eddy Tap Wizard marker block in printer.cfg: "
        "opening/closing marker count does not match.",
        file=sys.stderr,
    )
    raise SystemExit(2)

if len(start_markers) > 1:
    print(
        "Multiple Klipper Eddy Tap Wizard marker blocks were found in printer.cfg.",
        file=sys.stderr,
    )
    raise SystemExit(2)

if start_markers and start_markers[0] > end_markers[0]:
    print(
        "Malformed Klipper Eddy Tap Wizard marker block in printer.cfg: "
        "closing marker appears before opening marker.",
        file=sys.stderr,
    )
    raise SystemExit(2)
include_rx = re.compile(r'^\s*\[include\s+([^\]]+)\]\s*(?:#.*)?$', re.IGNORECASE)

result = []
skipping_marker = False

for line in lines:
    stripped = line.strip()

    if stripped == marker_start:
        skipping_marker = True
        continue

    if skipping_marker:
        if stripped == marker_end:
            skipping_marker = False
        continue

    match = include_rx.match(line.rstrip("\n"))
    if match:
        spec = match.group(1).strip()
        normalized = spec[2:] if spec.startswith("./") else spec

        # Remove only includes scoped to the canonical Eddy directory.
        if normalized.startswith("eddy/"):
            continue

        if os.path.isabs(spec):
            prefix = os.path.normpath(eddy_dir) + os.sep
            if os.path.normpath(spec).startswith(prefix):
                continue

    result.append(line)

with open(restore_bundle, encoding="utf-8") as f:
    restored = f.read().rstrip()

if restored:
    split = next((i for i,line in enumerate(result) if line.startswith("#*#")), len(result))
    autosave = result[split:]
    result = result[:split]
    while result and not result[-1].strip():
        result.pop()

    result.extend([
        "\n",
        "\n",
        "#####################################################################\n",
        "# Restored by Klipper Eddy Tap Wizard Full Uninstall\n",
        "#####################################################################\n",
        "\n",
        restored + "\n\n",
    ])
    result.extend(autosave)

with open(output, "w", encoding="utf-8") as f:
    f.writelines(result)
PY
    then
        rm -rf -- "${workdir}"
        die "Unable to prepare the restored printer.cfg. Nothing was changed."
    fi

    # Verify the temporary printer.cfg contains every planned restored section
    # before the first modification is made.
    for section in "${restore_sections[@]}"; do
        grep -Eqi "^[[:space:]]*\\[${section}\\][[:space:]]*(#.*)?$" "${new_printer}" \
            || {
                rm -rf -- "${workdir}"
                die "Preflight verification failed for restored [${section}]. Nothing was changed."
            }
    done

    printf '\n%sFull uninstall plan%s\n' "${BOLD}" "${RESET}"
    printf '%s\n' "------------------------------------------------------------"
    printf 'Eddy probe:                  %s\n' "${probe_name}"
    printf 'Probe I2C MCU:               %s\n' "${eddy_mcu}"

    if [[ "${eddy_mcu,,}" != *eddy* ]]; then
        warn "The probe references MCU '${eddy_mcu}', which is not clearly Eddy-owned."
        warn "If that MCU section is stored in eddy.cfg, Full Uninstall will restore it to printer.cfg instead of deleting it."
    fi

    if (( ${#restore_sections[@]} > 0 )); then
        printf 'Sections restored to printer.cfg:\n'
        for section in "${restore_sections[@]}"; do
            printf '  [%s]\n' "${section}"
        done
    else
        printf 'Sections restored to printer.cfg: none\n'
    fi

    printf '\n'
    ask_yes_no "Apply this Full Eddy Uninstall plan?" "n" \
        || { rm -rf -- "${workdir}"; exit 0; }

    # No configuration changes occur before this point.
    backup_path "${PRINTER_CFG}" "printer.cfg.before_full_eddy_uninstall"
    backup_path "${EDDY_DIR}" "eddy.before_full_uninstall"


    cat "${new_printer}" > "${PRINTER_CFG}" \
        || die "Failed to write restored printer.cfg. Backups are available at ${BACKUP_DIR}."

    rm -rf -- "${EDDY_DIR}" \
        || die "Failed to remove ${EDDY_DIR}. Backups are available at ${BACKUP_DIR}."

    # gcode_shell_command.py is intentionally preserved because another user
    # configuration may depend on it. Full uninstall only removes project state.
    rm -rf -- "${STATE_DIR}" 2>/dev/null || true

    rebuild_active_tree

    for section in "${restore_sections[@]}"; do
        record="$(section_record_for_active_name "${section}" || true)"
        [[ -n "${record}" ]] \
            || die "Post-uninstall verification could not find restored [${section}]. Backups are available at ${BACKUP_DIR}."
    done

    [[ ! -e "${EDDY_DIR}" && ! -L "${EDDY_DIR}" ]] \
        || die "Post-uninstall verification found ${EDDY_DIR} still present."

    rm -rf -- "${workdir}"

    printf '\n%sFull Eddy Uninstall complete.%s\n' "${GREEN}${BOLD}" "${RESET}"
    printf 'Backups:\n  %s\n' "${BACKUP_DIR}"
    printf '\n'
    printf '%s\n' "Klipper was NOT restarted automatically."
    printf '%s\n' "gcode_shell_command.py was preserved."
    printf '\n'
    warn "If Eddy was your Z endstop/probe, configure a replacement probe or physical Z endstop before restarting Klipper."
    printf '\n'

    exit 0
}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

select_machine_type
rebuild_active_tree
scan_all_cfg_files
scan_eddy_families
report_discovery

if [[ "${UNINSTALL_WIZARD}" -eq 1 ]]; then
    uninstall_wizard_only
fi

if [[ "${FULL_UNINSTALL}" -eq 1 ]]; then
    full_uninstall_eddy
fi

if [[ "${DETECT_ONLY}" -eq 1 ]]; then
    printf '\n%sActive config tree%s\n' "${BOLD}" "${RESET}"
    printf '%s\n' "------------------------------------------------------------"
    printf '  %s\n' "${ACTIVE_CFG_FILES[@]}"
    printf '\nDetection complete. No files were modified.\n'

    if [[ "${DETECT_ONLY_FROM_MENU}" -eq 1 ]]; then
        printf '\n'
        read -r -p "Press Enter to return to the main menu..."

        if [[ "${AUTO_YES}" -eq 1 ]]; then
            exec "${SCRIPT_PATH}" --yes
        else
            exec "${SCRIPT_PATH}"
        fi
    fi

    exit 0
fi

handle_non_native_family

setup_args=("$CONFIG_DIR" "$STATE_DIR" "$KLIPPER_EXTRAS_DIR" --machine "$MACHINE_TYPE")
if (( PREVIEW )); then setup_args+=(--preview); fi
if (( SHOW_DIFF )); then setup_args+=(--diff); fi
if (( AFTER_PULL )); then setup_args+=(--update); fi
if (( AUTO_YES )); then setup_args+=(--yes); fi
python3 -B "$SCRIPT_DIR/scripts/install_eddy.py" "${setup_args[@]}" -- "${INACTIVE_EDDY_FILES[@]}"
