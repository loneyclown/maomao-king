"""Common event timestamps and bounded local application log files."""
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


APP_LOG_PATH = Path('logs/app.log')


def format_log(message, when=None):
    return f'[{(when or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")}] {message}'


def event(message):
    logging.getLogger('maomao.events').info(message)
    return format_log(message)


def configure_logging(data):
    path = data/APP_LOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=5*1024*1024, backupCount=3, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s',datefmt='%Y-%m-%d %H:%M:%S'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    return handler
