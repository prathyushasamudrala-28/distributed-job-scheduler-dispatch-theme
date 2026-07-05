"""
Emits real-time events to every browser connected to the dashboard.

This module is intentionally usable from three different OS processes
(the Flask API, the worker, and the scheduler) even though only the API
process runs an actual Socket.IO server. We do that via python-socketio's
RedisManager in write-only mode: it publishes messages onto Redis in the
exact wire format Flask-SocketIO's server expects, so any server process
subscribed to that Redis instance re-broadcasts them to its connected
clients -- without the worker/scheduler needing to hold any websocket
connections themselves.

Reference: "Emitting from an External Process" in the Flask-SocketIO docs.
"""
import logging
import socketio as _socketio_pkg

from app.config import Config

log = logging.getLogger("realtime")

_manager = None


def _get_manager():
    global _manager
    if _manager is None:
        # IMPORTANT: Flask-SocketIO's server uses the channel name
        # "flask-socketio" by default when given message_queue=<redis url>
        # (see app/__init__.py). Plain python-socketio's RedisManager
        # defaults to "socketio" instead -- a mismatch here means events
        # get published but the server never sees them, with no error on
        # either side. The channel name must match exactly.
        _manager = _socketio_pkg.RedisManager(Config.REDIS_URL, write_only=True, channel="flask-socketio")
    return _manager


def emit_event(event: str, data: dict):
    """Best-effort broadcast. Real-time updates are a UX enhancement, not
    a correctness requirement -- the dashboard's periodic poll is still a
    fallback -- so a Redis hiccup here must never break job processing or
    API responses."""
    try:
        _get_manager().emit(event, data)
    except Exception:
        log.debug("Realtime emit failed (non-fatal)", exc_info=True)
