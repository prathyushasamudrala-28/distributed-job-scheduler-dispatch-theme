from flask import request, jsonify, current_app


class ApiError(Exception):
    """Raised anywhere in the app; caught by the global error handler in
    app/__init__.py so every error response has the same JSON shape."""

    def __init__(self, message, status_code=400, code="BAD_REQUEST"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code

    def to_response(self):
        return jsonify({"error": {"code": self.code, "message": self.message}}), self.status_code


def paginate(query, serializer=None):
    """Applies ?page=&page_size= to a SQLAlchemy query and returns a
    standard envelope: {data, pagination: {page, page_size, total, pages}}"""
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except ValueError:
        page = 1
    try:
        page_size = int(request.args.get("page_size", current_app.config["DEFAULT_PAGE_SIZE"]))
    except ValueError:
        page_size = current_app.config["DEFAULT_PAGE_SIZE"]
    page_size = max(1, min(page_size, current_app.config["MAX_PAGE_SIZE"]))

    total = query.order_by(None).count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()

    if serializer:
        items = [serializer(i) for i in items]

    return {
        "data": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": (total + page_size - 1) // page_size if page_size else 0,
        },
    }


def require_fields(body: dict, fields: list):
    missing = [f for f in fields if body.get(f) in (None, "")]
    if missing:
        raise ApiError(f"Missing required field(s): {', '.join(missing)}", 422, "VALIDATION_ERROR")
