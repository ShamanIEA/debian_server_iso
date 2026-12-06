#!/usr/bin/env bash

# ============================================================
# DEBIAN MANAGEMENT TOOLS
# Common library
# Version: 1.0.0-rc.7
# ============================================================

MAG_HOME="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
MAG_SCRIPTS="$MAG_HOME/scripts"
MAG_CONFIG="$MAG_HOME/config"
MAG_BACKUP="$MAG_HOME/backup"
MAG_LOG="$MAG_HOME/log"
MAG_MENU="$MAG_CONFIG/menu.conf"

MAG_VERSION="$(cat "$MAG_HOME/VERSION")"

declare -A MAG_COLORS=()
declare -a MAG_COMMANDS=()

MAG_LANG="en"

# ------------------------------------------------------------
# Language
# ------------------------------------------------------------

mag_tr() {
    if [[ "$MAG_LANG" == "ru" ]]; then
        printf '%s' "$2"
    else
        printf '%s' "$1"
    fi
}

# ------------------------------------------------------------
# Colors
# ------------------------------------------------------------

mag_color() {
    local key="$1"

    if [[ -t 1 && "${TERM:-dumb}" != "dumb" ]]; then
        printf '\033[%sm' "${MAG_COLORS[$key]:-0}"
    fi
}

mag_reset() {
    if [[ -t 1 && "${TERM:-dumb}" != "dumb" ]]; then
        printf '\033[0m'
    fi
}

mag_line() {
    mag_color number
    printf '%s\n' \
        '----------------------------------------------------------------'
    mag_reset
}

mag_info() {
    mag_color header
    printf '%s\n' "$*"
    mag_reset
}

mag_ok() {
    mag_color success
    printf '[OK] %s\n' "$*"
    mag_reset
}

mag_warn() {
    mag_color warning
    printf '[WARNING] %s\n' "$*"
    mag_reset
}

mag_error() {
    mag_color error
    printf '[ERROR] %s\n' "$*"
    mag_reset
}

# ------------------------------------------------------------
# Logging
# ------------------------------------------------------------

mag_log() {
    local timestamp

    timestamp="$(date -u '+%Y-%m-%d %H:%M:%SZ')"

    (
        umask 077
        mkdir -p "$MAG_LOG"

        printf '%s | %s\n' "$timestamp" "$*" \
            >> "$MAG_LOG/management.log"
    ) || mag_warn "Unable to write management log"
}

# ------------------------------------------------------------
# Permissions
# ------------------------------------------------------------

mag_require_root() {
    if (( EUID != 0 )); then
        mag_error "$(mag_tr \
            'Root privileges required' \
            'Необходимы права root')"

        return 1
    fi
}

# ------------------------------------------------------------
# Menu validation
# ------------------------------------------------------------

mag_validate_menu() {
    local file="${1:-$MAG_MENU}"

    [[ -s "$file" ]] || return 1

    jq -e '

        def safe_text:
            type == "string"
            and length > 0
            and length <= 80
            and (test("[[:cntrl:]]") | not);

        def safe_name:
            type == "string"
            and test("^[a-z][a-z0-9-]{0,47}$")
            and . != "deb-mag-help";

        def safe_color:
            type == "number"
            and floor == .
            and (
                (. >= 30 and . <= 37)
                or
                (. >= 90 and . <= 97)
            );

        (.language == "en" or .language == "ru")

        and (.clear_screen | type == "boolean")
        and (.show_version | type == "boolean")
        and (.show_disabled | type == "boolean")

        and (
            .colors
            | type == "object"
            and (
                keys == [
                    "command",
                    "description",
                    "error",
                    "group",
                    "header",
                    "number",
                    "prompt",
                    "success",
                    "warning"
                ]
            )
            and all(.[]; safe_color)
        )

        and (
            .groups
            | type == "array"
            and length > 0
        )

        and all(
            .groups[];

            (.id | safe_name)
            and (.title.en | safe_text)
            and (.title.ru | safe_text)

            and (.commands | type == "array")

            and all(
                .commands[];

                (.name | safe_name)
                and (.en | safe_text)
                and (.ru | safe_text)
                and (.enabled | type == "boolean")
                and (.number | type == "number" and floor == . and . >= 1 and . <= 30)
            )
        )

        and (
            [.groups[].commands[]] | length <= 30
        )

        and (
            [.groups[].commands[].name]
            | length == (unique | length)
        )

        and (
            [.groups[].commands[].number]
            | length == (unique | length)
        )

        and (
            [.groups[].id]
            | length == (unique | length)
        )

    ' "$file" >/dev/null
}

# ------------------------------------------------------------
# Load menu configuration
# ------------------------------------------------------------

mag_load_menu() {
    if ! command -v jq >/dev/null 2>&1; then
        mag_error "Required package not found: jq"
        return 1
    fi

    if ! mag_validate_menu "$MAG_MENU"; then
        mag_error "Invalid menu configuration"
        return 1
    fi

    MAG_LANG="$(jq -r '.language' "$MAG_MENU")"

    MAG_COLORS=()

    while IFS=$'\t' read -r key value; do
        MAG_COLORS["$key"]="$value"
    done < <(
        jq -r '
            .colors
            | to_entries[]
            | [.key, .value]
            | @tsv
        ' "$MAG_MENU"
    )
}

# ------------------------------------------------------------
# Render menu
# ------------------------------------------------------------

mag_render_menu() {
    local number=0
    local kind name description enabled item_number
    local suffix
    local show_version

    MAG_COMMANDS=()

    mag_line

    mag_color header
    printf '%s\n' 'DEBIAN MANAGEMENT TOOLS'
    mag_reset

    show_version="$(jq -r '.show_version' "$MAG_MENU")"

    if [[ "$show_version" == "true" ]]; then
        printf 'Version: %s\n' "$MAG_VERSION"
    fi

    mag_line

    while IFS=$'\t' read -r \
        kind name description enabled item_number
    do

        if [[ "$kind" == "G" ]]; then
            printf '\n'

            mag_color group
            printf '%s\n' "$name"
            mag_reset

            continue
        fi

        number="$item_number"

        suffix=""

        if [[ "$enabled" != "true" ]]; then

            suffix="$(mag_tr \
                ' [DISABLED]' \
                ' [ОТКЛЮЧЕНО]')"

        elif [[ ! -f "$MAG_SCRIPTS/$name" ||
                ! -x "$MAG_SCRIPTS/$name" ]]; then

            suffix="$(mag_tr \
                ' [PENDING]' \
                ' [В РАЗРАБОТКЕ]')"

        else

            MAG_COMMANDS[$number]="$name"

        fi

        mag_color number
        printf '%2d. ' "$number"
        mag_reset

        mag_color command
        printf '%-21s ' "$name"
        mag_reset

        mag_color description
        printf '%s' "$description"
        mag_reset

        if [[ -n "$suffix" ]]; then
            mag_color warning
            printf '%s' "$suffix"
            mag_reset
        fi

        printf '\n'

    done < <(
        jq -r \
            --arg lang "$MAG_LANG" '

            .show_disabled as $show

            | .groups[]

            | (
                .commands
                | map(select(.enabled or $show))
              ) as $commands

            | select($commands | length > 0)

            | (
                ["G", .title[$lang], "-", "-", "0"],
                (
                    $commands[]
                    | [
                        "C",
                        .name,
                        .[$lang],
                        (.enabled | tostring),
                        (.number | tostring)
                    ]
                )
              )

            | @tsv

        ' "$MAG_MENU"
    )

    printf '\n'
    mag_line

    mag_color header
    printf '40. %s\n' "$(mag_tr \
        'Menu Settings' \
        'Настройки меню')"
    mag_reset

    mag_color error
    printf ' 0. %s\n' "$(mag_tr \
        'Exit' \
        'Выход')"
    mag_reset

    mag_line
}

# ------------------------------------------------------------
# Pause
# ------------------------------------------------------------

mag_pause() {
    local unused

    printf '\n'

    read -r -p "$(mag_tr \
        'Press Enter to continue...' \
        'Нажмите Enter для продолжения...')" \
        unused || true
}

# ------------------------------------------------------------
# Edit menu settings
# ------------------------------------------------------------

mag_edit_menu() {
    local temp

    mag_require_root || return 1

    temp="$(mktemp "$MAG_CONFIG/.menu.XXXXXX")" \
        || return 1

    if ! cp -- "$MAG_MENU" "$temp"; then
        rm -f -- "$temp"
        return 1
    fi

    if ! nano -- "$temp"; then
        rm -f -- "$temp"
        mag_warn "Editor interrupted"
        return 1
    fi

    if ! mag_validate_menu "$temp"; then

        mag_error "$(mag_tr \
            'Invalid configuration. Changes rejected.' \
            'Ошибка конфигурации. Изменения отклонены.')"

        rm -f -- "$temp"
        mag_log "MENU CONFIGURATION REJECTED"

        return 1
    fi

    if ! mkdir -p "$MAG_BACKUP" ||
       ! cp -- "$MAG_MENU" \
          "$MAG_BACKUP/menu.conf.previous" ||
       ! chmod 600 "$temp" ||
       ! mv -f -- "$temp" "$MAG_MENU"
    then
        rm -f -- "$temp"
        mag_error "Unable to save configuration"
        return 1
    fi

    mag_load_menu || return 1

    mag_log "MENU CONFIGURATION UPDATED"

    mag_ok "$(mag_tr \
        'Configuration saved' \
        'Конфигурация сохранена')"
}

# ------------------------------------------------------------
# Execute selected command
# ------------------------------------------------------------

mag_execute() {
    local number="$1"
    local command="${MAG_COMMANDS[$number]:-}"
    local result=0

    if [[ -z "$command" ]]; then

        mag_warn "$(mag_tr \
            'Command unavailable' \
            'Команда недоступна')"

        return 1
    fi

    mag_log "START | $command"

    "$MAG_SCRIPTS/$command" || result=$?

    mag_log "END | $command | EXIT=$result"

    if (( result != 0 )); then
        mag_warn "Exit code: $result"
    fi

    return "$result"
}

# ------------------------------------------------------------
# Main menu loop
# ------------------------------------------------------------

mag_main_menu() {
    local choice

    mag_load_menu || return 1

    while true; do

        if [[ -t 1 &&
              "${TERM:-dumb}" != "dumb" &&
              "$(jq -r '.clear_screen' "$MAG_MENU")" == "true" ]]
        then
            clear || true
        fi

        mag_render_menu

        mag_color prompt
        printf '%s: ' "$(mag_tr \
            'Select option' \
            'Выберите пункт')"
        mag_reset

        if ! read -r choice; then
            return 0
        fi

        case "$choice" in

            0|00)
                return 0
                ;;

            40)
                mag_edit_menu || true
                mag_pause
                ;;

            *)
                if [[ "$choice" =~ ^[0-9]{1,2}$ ]] &&
                   (( 10#$choice >= 1 &&
                      10#$choice <= 30 ))
                then

                    printf '\n'

                    mag_execute "$((10#$choice))" || true
                    mag_load_menu || return 1 # deb-mag dev.2: refresh language
                    mag_pause

                else

                    mag_warn "$(mag_tr \
                        'Invalid option' \
                        'Неверный пункт меню')"

                    mag_pause

                fi
                ;;

        esac

    done
}

# ============================================================
# END OF COMMON LIBRARY
# ============================================================
