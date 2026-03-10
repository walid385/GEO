from flask import Flask
from dotenv import load_dotenv


def create_app() -> Flask:
    load_dotenv()
    app = Flask(__name__)

    from app.routes import bp
    app.register_blueprint(bp)

    return app
