#!/usr/bin/env bash
# Source from the host deploy script after its exact-commit verification.
# The caller provides the existing Compose command in the ETA_COMPOSE array.

eta_wallet_configure() {
    local flags
    local directory="$1"
    flags="$("${ETA_COMPOSE[@]}" config --format json | python3 -c '
import json, sys
api = json.load(sys.stdin)["services"]["api"].get("environment", {})
for key in ("APPLE_WALLET_ENABLED", "APPLE_APNS_ENABLED", "GOOGLE_WALLET_ENABLED"):
    value = str(api.get(key, "false")).strip().lower()
    if value not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
        sys.exit("Invalid Wallet enablement flag in Compose environment")
    print("true" if value in {"true", "1", "yes", "on"} else "false")
')" || return 1
    local -a enabled
    mapfile -t enabled <<< "$flags"
    if (( ${#enabled[@]} != 3 )); then
        return 1
    fi
    if [[ ${enabled[1]} == true && ${enabled[0]} != true ]]; then
        printf '%s\n' 'APPLE_APNS_ENABLED requires APPLE_WALLET_ENABLED.' >&2
        return 1
    fi
    if [[ ${enabled[0]} == true ]]; then
        ETA_COMPOSE+=(-f "$directory/docker-compose.wallet.yml")
    fi
    if [[ ${enabled[2]} == true ]]; then
        ETA_COMPOSE+=(-f "$directory/docker-compose.google-wallet.yml")
    fi
    "${ETA_COMPOSE[@]}" config --quiet
}

eta_quiesce() {
    "${ETA_COMPOSE[@]}" --profile wallet stop wallet-worker api
}

eta_wallet_start() {
    "${ETA_COMPOSE[@]}" --profile wallet up -d --wait --wait-timeout 90 --no-deps wallet-worker
}
