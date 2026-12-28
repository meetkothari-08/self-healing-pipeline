import signal
import threading


def stop_on_signals() -> threading.Event:
    """Return an event that is set on Ctrl+C or `docker stop`, so loops can finish cleanly."""
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    return stop
