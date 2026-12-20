from contextlib import contextmanager
from time import perf_counter
import logging

logger = logging.getLogger("uvicorn.error")


@contextmanager
def timing(operation, **fields):
    start = perf_counter()
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = type(exc).__name__
        raise
    finally:
        logger.info("tabletalk operation=%s elapsed_ms=%.1f outcome=%s fields=%s",
                    operation, (perf_counter() - start) * 1000, outcome, fields)
