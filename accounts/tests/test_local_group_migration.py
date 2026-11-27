from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase, override_settings

migration = import_module("accounts.migrations.0007_local_group_permissions")


class LocalGroupNameMigrationTests(TestCase):
    """The earlier migrations granted the local group's permissions to "ZAM-local" whatever LOCAL_GROUP_NAME was."""

    def migrate(self):
        migration.grant_configured_group(apps, type("SchemaEditor", (), {"connection": connection})())

    def test_another_name_gets_the_permissions(self):
        former = Group.objects.get(name="ZAM-local")
        granted = set(former.permissions.all())
        self.assertTrue(granted)
        with override_settings(LOCAL_GROUP_NAME="Werkstatt-lokal"):
            self.migrate()
        self.assertEqual(set(Group.objects.get(name="Werkstatt-lokal").permissions.all()) & granted, granted)
        self.assertFalse(Group.objects.filter(name="ZAM-local").exists())  # made only by the migrations

    def test_a_former_group_with_members_stays(self):
        get_user_model().objects.create_user(username="ada").groups.add(Group.objects.get(name="ZAM-local"))
        with override_settings(LOCAL_GROUP_NAME="Werkstatt-lokal"):
            self.migrate()
        self.assertTrue(Group.objects.filter(name="ZAM-local").exists())
        self.assertTrue(Group.objects.get(name="Werkstatt-lokal").permissions.exists())

    def test_the_usual_name_is_left_alone(self):
        before = set(Group.objects.get(name="ZAM-local").permissions.all())
        self.migrate()
        self.assertEqual(set(Group.objects.get(name="ZAM-local").permissions.all()), before)
