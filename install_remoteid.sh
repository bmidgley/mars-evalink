#!/usr/bin/env bash
# Install a systemd service that starts run_remoteid_feed.py at boot and
# writes stdout/stderr to the journal.
set -euo pipefail

SERVICE_NAME="remoteid"
UNIT_PATH="/etc/systemd/system/${SERVICE_NAME}.service"

usage() {
    cat <<EOF
Usage: $0

Install and enable ${SERVICE_NAME}.service so run_remoteid_feed.py starts
automatically and logs to the systemd journal. Run as the account that
should own the service; sudo is requested only for system changes.

The service uses the python found on the caller's PATH.

Environment:
  REMOTEID_USER   Account that owns the process (default: the caller)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    usage
    exit 0
fi

# Resolve python from the caller's PATH before any sudo. Root's PATH
# typically points at /usr/bin/python3, which does not see a user venv.
if [[ "${EUID}" -eq 0 ]]; then
    echo "ERROR: Run $0 without sudo so the caller's python can be found on PATH." >&2
    echo "The installer will ask for sudo when it needs to write the systemd unit." >&2
    exit 1
fi

# Absolute path of the python on PATH. Do not follow symlinks: a venv
# python is often a symlink to the system interpreter, and resolving it
# would drop the venv site-packages.
caller_python() {
    local py=""
    if py="$(type -P python 2>/dev/null)" && [[ -n "${py}" ]]; then
        :
    elif py="$(type -P python3 2>/dev/null)" && [[ -n "${py}" ]]; then
        :
    else
        return 1
    fi
    if [[ "${py}" != /* ]]; then
        py="$(cd "$(dirname "${py}")" && pwd)/$(basename "${py}")"
    fi
    printf '%s\n' "${py}"
}

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FEED_SCRIPT="${REPO_ROOT}/run_remoteid_feed.py"
ENV_FILE="${REPO_ROOT}/.env"

if [[ ! -f "${FEED_SCRIPT}" ]]; then
    echo "ERROR: ${FEED_SCRIPT} not found." >&2
    exit 1
fi

SERVICE_USER="${REMOTEID_USER:-$(id -un)}"
if [[ "${SERVICE_USER}" == "root" ]]; then
    echo "ERROR: Set REMOTEID_USER to the account that should own the service." >&2
    exit 1
fi

if ! id "${SERVICE_USER}" >/dev/null 2>&1; then
    echo "ERROR: User ${SERVICE_USER} does not exist." >&2
    exit 1
fi

if ! PYTHON="$(caller_python)"; then
    echo "ERROR: python not found on PATH." >&2
    exit 1
fi

if [[ ! -x "${PYTHON}" ]]; then
    echo "ERROR: ${PYTHON} is not executable." >&2
    exit 1
fi

if [[ ! -f "${ENV_FILE}" ]]; then
    echo "ERROR: ${ENV_FILE} is required. Set REMOTEID_PORT, MQTT_TOPIC, and MQTT_SERVER." >&2
    exit 1
fi

missing_env=0
for var in REMOTEID_PORT MQTT_TOPIC MQTT_SERVER; do
    if ! grep -Eq "^[[:space:]]*${var}=" "${ENV_FILE}"; then
        echo "ERROR: ${ENV_FILE} is missing ${var}." >&2
        missing_env=1
    fi
done
if [[ "${missing_env}" -ne 0 ]]; then
    exit 1
fi

if ! "${PYTHON}" -c "import serial, paho.mqtt.client" >/dev/null 2>&1; then
    echo "ERROR: ${PYTHON} cannot import pyserial and paho-mqtt." >&2
    echo "Install them into that interpreter, then rerun this script:" >&2
    echo "  ${PYTHON} -m pip install pyserial paho-mqtt python-dotenv" >&2
    exit 1
fi

echo "Using python: ${PYTHON}"

# Serial devices are typically owned by group dialout on Debian/Ubuntu.
SERIAL_GROUP_LINE=""
if getent group dialout >/dev/null 2>&1; then
    sudo usermod -aG dialout "${SERVICE_USER}"
    SERIAL_GROUP_LINE="SupplementaryGroups=dialout"
fi

SERVICE_GROUP="$(id -gn "${SERVICE_USER}")"

UNIT_TMP="$(mktemp)"
trap 'rm -f "${UNIT_TMP}"' EXIT

{
    cat <<EOF
[Unit]
Description=RemoteID serial feed to MQTT
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
EOF
    if [[ -n "${SERIAL_GROUP_LINE}" ]]; then
        echo "${SERIAL_GROUP_LINE}"
    fi
    cat <<EOF
WorkingDirectory=${REPO_ROOT}
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-${ENV_FILE}
ExecStart=${PYTHON} ${FEED_SCRIPT}
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${SERVICE_NAME}

[Install]
WantedBy=multi-user.target
EOF
} > "${UNIT_TMP}"

sudo cp "${UNIT_TMP}" "${UNIT_PATH}"
sudo chmod 644 "${UNIT_PATH}"
sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}.service"
sudo systemctl restart "${SERVICE_NAME}.service"

echo "Installed ${UNIT_PATH}"
echo "Service ${SERVICE_NAME} is enabled and started as ${SERVICE_USER}."
echo "Follow logs with: journalctl -u ${SERVICE_NAME} -f"
