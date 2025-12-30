from flask import Flask, render_template
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_mail import Mail

from config import Config

# Initialize extensions (without app for now)
db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()
mail = Mail()

login_manager.login_view = 'auth.login'

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Initialize extensions with app
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    mail.init_app(app)

    # Initialize stream manager with app context
    from .stream_manager import init_stream_manager
    init_stream_manager(app)

    # Import blueprints
    from .routes import auth, dashboard
    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)

    from .routes.stream import stream_bp
    app.register_blueprint(stream_bp)

    # Landing page route
    @app.route('/')
    def landing():
        return render_template('landing.html')

    return app