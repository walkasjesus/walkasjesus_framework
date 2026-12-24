#!/bin/bash

colorize_status() {
    if [[ ! -t 1 || -n "${NO_COLOR:-}" || "${TERM:-}" == dumb ]]; then
        cat
        return
    fi

    local line color
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            ERROR:*|*DELETE*) color=$'\033[31m' ;;
            WARN:*|WARNING:*|*' changed') color=$'\033[33m' ;;
            *' Ended '*|*' unchanged'|*'Finished '*) color=$'\033[32m' ;;
            INFO:*) color=$'\033[36m' ;;
            *) color= ;;
        esac
        if [[ -n "$color" ]]; then
            printf '%s%s\033[0m\n' "$color" "$line"
        else
            printf '%s\n' "$line"
        fi
    done
}
