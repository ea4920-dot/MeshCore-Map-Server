
"""Run MeshCore repeater directory synchronisation periodically."""

import logging
import os
import time
from pathlib import Path

from network.repeater_sync import sync_repeaters

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

INTERVAL = 24 * 60 * 60
RETRY_INTERVAL = 60 * 60

db_path = Path(os.getenv("DATA_DIR", "/data")) / "wardriver.sqlite"

while True:
    try:
        if not db_path.exists():
            raise FileNotFoundError(f"Database unavailable: {db_path}")

        result = sync_repeaters(db_path)
        logging.info("Repeater sync successful: %s", result)
        time.sleep(INTERVAL)

    except Exception:
        logging.exception("Repeater sync failed")
        time.sleep(RETRY_INTERVAL)
