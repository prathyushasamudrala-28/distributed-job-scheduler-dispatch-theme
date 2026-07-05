import logging

from flask import Flask, jsonify
from flask_cors import CORS

from app.config import Config
from app.extensions import db, limiter, socketio
from app.utils.helpers import ApiError


def create_app(testing=False):
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config["TESTING"] = testing

    CORS(app, resources={r"/api/*": {"origins": "*"}})

    db.init_app(app)
    limiter.init_app(app)
    # Rate limits would make the test suite flaky (many requests fired in
    # quick succession by design, e.g. the concurrency test) -- disable
    # enforcement under pytest while keeping it fully active otherwise.
    limiter.enabled = not app.config.get("TESTING", False)

    if not app.config.get("TESTING", False):
        # message_queue wires this server process into the same Redis
        # channel that worker.py / scheduler.py publish into (see
        # app/utils/realtime.py), so events from those processes reach
        # browsers connected here.
        socketio.init_app(app, message_queue=Config.REDIS_URL)
    else:
        socketio.init_app(app)

    logging.basicConfig(level=logging.INFO)

    # --- Blueprints ---------------------------------------------------
    from app.auth.routes import bp as auth_bp
    from app.projects.routes import bp as projects_bp
    from app.orgs.routes import bp as orgs_bp
    from app.queues.routes import bp as queues_bp
    from app.queues.retry_policy_routes import bp as retry_policy_bp
    from app.jobs.routes import bp as jobs_bp
    from app.workers.routes import bp as workers_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(orgs_bp)
    app.register_blueprint(queues_bp)
    app.register_blueprint(retry_policy_bp)
    app.register_blueprint(jobs_bp)
    app.register_blueprint(workers_bp)

    # --- Error handling -------------------------------------------------
    @app.errorhandler(ApiError)
    def handle_api_error(err):
        return err.to_response()

    @app.errorhandler(404)
    def handle_404(err):
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Resource not found"}}), 404

    @app.errorhandler(405)
    def handle_405(err):
        return jsonify({"error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed"}}), 405

    @app.errorhandler(429)
    def handle_429(err):
        return jsonify({"error": {"code": "RATE_LIMITED", "message": "Too many requests -- please slow down."}}), 429

    @app.errorhandler(Exception)
    def handle_unexpected(err):
        app.logger.exception("Unhandled exception")
        return jsonify({"error": {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred"}}), 500

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    return app
