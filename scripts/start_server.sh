
#!/bin/sh
set -eu

shutdown() {
    trap - TERM INT

    echo "Stopping MeshCore Map Server..."

    kill -TERM "$SERVER_PID" "$SYNC_PID" 2>/dev/null || true

    wait "$SERVER_PID" 2>/dev/null || true
    wait "$SYNC_PID" 2>/dev/null || true
}

if [ "${RF_CRC_AUTO_PREPARE:-0}" = 1 ] && [ "${RF_CRC_STARTUP_DONE:-0}" != 1 ]; then
    exec python /app/scripts/activate_crc_terrain.py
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
    sleep 5
done

echo "A MeshCore service stopped unexpectedly"
shutdown
exit 1
