from pathlib import Path

from flask import Flask
from dotenv import load_dotenv

BRAIN_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def create_app() -> Flask:
    # Load GEO's own .env
    load_dotenv()
    # Also load doc-fetcher .env for web source credentials
    doc_fetcher_env = BRAIN_ROOT / ".claude" / "skills" / "doc-fetcher" / ".env"
    if doc_fetcher_env.exists():
        load_dotenv(doc_fetcher_env)

    app = Flask(__name__)

    from app.routes import bp
    app.register_blueprint(bp)

    return app
