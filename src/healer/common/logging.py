import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path("data/logs")


def setup_logging(component: str) -> None:
    """Log to the console and to data/logs/<component>.log, where the agent can read it."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    file = RotatingFileHandler(
        LOG_DIR / f"{component}.log", maxBytes=5_000_000, backupCount=2, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.StreamHandler(), file],
        force=True,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
