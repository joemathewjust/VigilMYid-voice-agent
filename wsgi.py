"""Entry point for a production server: gunicorn wsgi:app"""
from voice_agent.server import create_app

app = create_app()
