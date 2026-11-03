"""Builds the isolated test database straight from the models.

Production schema changes are hand-written SQL (backend/sql/), not Django
migrations, so tests create every table from the current model definitions,
including the tables that are managed=False in production.
"""
from django.apps import apps
from django.test.runner import DiscoverRunner

PROJECT_APPS = ('accounts', 'api_events')


class ModelSchemaTestRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        self.unmanaged = [
            model for app in PROJECT_APPS
            for model in apps.get_app_config(app).get_models()
            if not model._meta.managed
        ]
        for model in self.unmanaged:
            model._meta.managed = True
        super().setup_test_environment(**kwargs)

    def teardown_test_environment(self, **kwargs):
        super().teardown_test_environment(**kwargs)
        for model in self.unmanaged:
            model._meta.managed = False
