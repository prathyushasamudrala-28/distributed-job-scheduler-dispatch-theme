import os
from app import create_app
from app.extensions import db, socketio

app = create_app()

if __name__ == "__main__":
    with app.app_context():
        db.create_all()  # for a real production system use Alembic migrations instead
    socketio.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000)),
        debug=os.getenv("FLASK_DEBUG", "1") == "1",
        allow_unsafe_werkzeug=True,  # fine for local/dev use; use a real server (gunicorn+eventlet) in production
    )
