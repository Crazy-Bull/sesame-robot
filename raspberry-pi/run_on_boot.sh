#!/usr/bin/env bash
set -u

REPO_DIR="/home/pi/sesame-robot/raspberry-pi"
LOG_FILE="/home/pi/sesame-boot.log"
LOCK_FILE="/tmp/sesame-boot.lock"

# Prevent duplicate instances
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    exit 0
fi

exec >>"$LOG_FILE" 2>&1

CHILD_PID=""
cleanup() {
    echo "[$(date)] Stopping Sesame boot launcher..."
    if [ -n "$CHILD_PID" ]; then
        kill -TERM "$CHILD_PID" 2>/dev/null || true
        wait "$CHILD_PID" 2>/dev/null || true
    fi
    exit 0
}
trap cleanup TERM INT HUP

echo "============================================================"
echo "[$(date)] Sesame boot launcher started"

# Give network, Bluetooth, and pigpiod a moment to come up on boot
sleep 5

cd "$REPO_DIR" || exit 1

while true; do
    echo "[$(date)] Launching xbox_main.py --auto --camera"
    /usr/bin/python3 -u "$REPO_DIR/xbox_main.py" --auto --camera &
    CHILD_PID=$!
    wait "$CHILD_PID"
    STATUS=$?
    CHILD_PID=""
    echo "[$(date)] xbox_main.py exited (status=$STATUS); restarting in 3s..."
    sleep 3
done
