"""Isolated test configuration. Never contacts the database in backend/.env."""
import os

os.environ['DATABASE_URL'] = 'postgresql://unused:unused@invalid/never_connected'
os.environ['DJANGO_SECRET_KEY'] = 'isolated-test-key-not-used-by-the-application'
from .settings import *  # noqa: E402,F403

DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
# Tables come from the models (see config/test_runner.py), not from migrations.
MIGRATION_MODULES = {'accounts': None, 'api_events': None}
TEST_RUNNER = 'config.test_runner.ModelSchemaTestRunner'
DJANGO_API_ENABLED = True
DEBUG = False
ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECRET_KEY = 'isolated-test-key-not-used-by-the-application'
PASSWORD_HASHERS = ['django.contrib.auth.hashers.PBKDF2PasswordHasher']
EVENTS_ENTRY_SECRET = 'isolated-test-entry-secret'
EVENTS_INTEGRATION_KEY = 'isolated-test-integration-key'
EVENTS_HOLIDAYS = []
