This project uses `db.create_all()` (see `seed.py` / `run.py`) for
simplicity in local development. For a production deployment, replace
that with Alembic migrations rooted in this directory:

    pip install alembic
    alembic init migrations
    # then generate/apply migrations as the schema evolves
