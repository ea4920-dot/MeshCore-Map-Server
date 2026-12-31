"""Keep the repeater directory up to date while the server runs."""

import logging
import os
import time
from pathlib import Path

from repeater_sync import LIVE_SOURCE_URL, sync_live, sync_repeaters

LIVE_INTERVAL = 60
# The full list is tens of megabytes, so match how often kingnode refreshes its copy.
FULL_INTERVAL = 6 * 60 * 60
FULL_RETRY_INTERVAL = 60 * 60


class SyncLoop:
    def __init__(self, db_path, live_enabled=bool(LIVE_SOURCE_URL)):
        self.db_path = db_path
        self.live_enabled = live_enabled
        self.live = []
        self.live_failing = False
        self.full_due = 0

    def tick(self, now):
        if not self.db_path.exists():
            logging.warning("Database unavailable: %s", self.db_path)
            return

        # Live first, so the full list never replaces fresher names or positions.
        if self.live_enabled:
            try:
                self.live = sync_live(self.db_path)
                if self.live_failing:
                    logging.info("Live repeater sync working again")
                self.live_failing = False
            except Exception as error:
                # Once per outage: this runs every minute.
                if not self.live_failing:
                    logging.warning("Live repeater sync failed: %s", error)
                self.live_failing = True

        if now >= self.full_due:
            try:
                result = sync_repeaters(self.db_path, self.live)
                logging.info("Repeater sync successful: %s", result)
                self.full_due = now + FULL_INTERVAL
            except Exception:
                logging.exception("Repeater sync failed")
                self.full_due = now + FULL_RETRY_INTERVAL


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    loop = SyncLoop(Path(os.getenv("DATA_DIR", "/data")) / "wardriver.sqlite")
    while True:
        loop.tick(time.monotonic())
        time.sleep(LIVE_INTERVAL)


if __name__ == "__main__":
    main()
