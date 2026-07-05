from flask_sqlalchemy import SQLAlchemy
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_socketio import SocketIO
import redis
from app.config import Config

db = SQLAlchemy()
redis_client = redis.Redis.from_url(Config.REDIS_URL, decode_responses=True)

# Rate limiting is backed by the same Redis instance used for pub/sub, so
# limits are enforced correctly across multiple API processes/workers
# rather than each process keeping its own in-memory counter.
limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=Config.REDIS_URL,
    default_limits=["200 per hour"],
)

# message_queue=Redis lets the worker and scheduler processes -- which
# never run a Socket.IO server themselves -- publish events that get
# broadcast to every browser connected to the API process. See
# app/utils/realtime.py for how they emit into it.
socketio = SocketIO(cors_allowed_origins="*", async_mode="threading")
