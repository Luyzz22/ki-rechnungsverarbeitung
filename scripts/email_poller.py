#!/usr/bin/env python3
"""Email Ingestion Poller — runs via systemd timer."""
import sys
import os
import logging
import fcntl
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_ROOT))

from dotenv import load_dotenv
load_dotenv(APP_ROOT / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("email-poller")

from modules.rechnungsverarbeitung.src.invoices.services.email_ingestion import EmailIngestionService

def main(lock_path: Path = Path("/run/lock/sbs-email-ingestion.lock")) -> int:
    """Run one poll; both CLI entry points share a non-blocking process lock."""
    os.chdir(APP_ROOT)
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(descriptor, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                logger.info("Another email poll is running; skipping this invocation")
                return 0
            svc = EmailIngestionService()
            results = svc.poll(raise_errors=True)
            logger.info("Email poll completed: %d invoice attachment(s)", len(results))
    except Exception as error:
        # Credentials or server responses must not be repeated in this message.
        logger.error("Email poll failed (%s)", type(error).__name__)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
