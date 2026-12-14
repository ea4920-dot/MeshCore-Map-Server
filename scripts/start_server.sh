#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PENDING_TERRAIN="${DATA_DIR:-/data}/terrain-pending/uploaded-terrain.tif"

shutdown() {
    trap - TERM INT

    echo "Stopping MeshCore Map Server..."

    kill -TERM "$SERVER_PID" "$SYNC_PID" 2>/dev/null || true

    wait "$SERVER_PID" 2>/dev/null || true
    wait "$SYNC_PID" 2>/dev/null || true
}

managed_terrain() {
    [ "${RF_CRC_AUTO_PREPARE:-0}" = 1 ]
}

if managed_terrain && [ "${RF_CRC_STARTUP_DONE:-0}" != 1 ]; then
    exec python "$SCRIPT_DIR/activate_crc_terrain.py"
fi

python -m scripts.repeater_sync_loop &
SYNC_PID=$!

gunicorn \
    --bind 0.0.0.0:8080 \
    --workers 2 \
    --threads 4 \
    --timeout 60 \
    app:app &
SERVER_PID=$!

trap 'shutdown; exit 0' TERM INT

echo "MeshCore Map Server started"
echo "Gunicorn PID: $SERVER_PID"
echo "Repeater sync PID: $SYNC_PID"

# Monitor both processes. If either exits unexpectedly,
# stop the other and let Docker restart the container.
while kill -0 "$SERVER_PID" 2>/dev/null &&
      kill -0 "$SYNC_PID" 2>/dev/null
do
    # A staged terrain upload is prepared and activated in place: stop the
    # workers gracefully (the upload response completes first), then rerun
    # activation, which starts this script again on the new terrain.
    if managed_terrain && [ -f "$PENDING_TERRAIN" ]; then
        echo "Terrain upload staged; preparing and activating terrain..."
        shutdown
        exec python "$SCRIPT_DIR/activate_crc_terrain.py"
    fi
    sleep 5
done

echo "A MeshCore service stopped unexpectedly"
shutdown
exit 1
