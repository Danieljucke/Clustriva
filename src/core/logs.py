"""Bounded local diagnostic log in the state folder.

The log holds operation summaries and errors, never session tokens or file contents. Rotation keeps the
total size bounded: one active file of at most MAX_BYTES plus BACKUPS older files.
"""
import logging
import logging.handlers
from pathlib import Path

MAX_BYTES = 512 * 1024
BACKUPS = 3
LOGGER_NAME = 'clustriva.app'


def configure(state_dir):
    """Attach a rotating file handler under <state>/logs and return the application logger."""
    folder = Path(state_dir) / 'logs'
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = logging.handlers.RotatingFileHandler(folder / 'clustriva.log', maxBytes=MAX_BYTES,
                                                   backupCount=BACKUPS, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    return logger


def null_logger():
    """A logger that discards records (used when no state folder may be touched, e.g. test mode)."""
    logger = logging.getLogger('clustriva.null')
    logger.propagate = False
    logger.addHandler(logging.NullHandler())
    return logger
