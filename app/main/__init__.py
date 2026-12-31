"""
Блюпринт основных маршрутов
"""
from flask import Blueprint

main_bp = Blueprint('main', __name__)

from app.main import routes
from app.main import requests_inbox

