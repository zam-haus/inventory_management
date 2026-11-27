from django.conf import settings
from django.db import migrations

# The name accounts.0002 and inventory.0020, 0022 and 0023 gave the local group, whatever LOCAL_GROUP_NAME is.
FORMER_NAME = "ZAM-local"


def grant_configured_group(apps, schema_editor):
    """An installation with another LOCAL_GROUP_NAME gets the local group's permissions for that group. The group
    named as before goes, unless it has members (then it is a group of its own)."""
    name = settings.LOCAL_GROUP_NAME
    if name == FORMER_NAME:
        return
    groups = apps.get_model("auth", "Group").objects.using(schema_editor.connection.alias)
    former = groups.filter(name=FORMER_NAME).first()
    if former is None:
        return
    group, _ = groups.get_or_create(name=name)
    group.permissions.add(*former.permissions.all())
    if not former.user_set.exists():
        former.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_team_emails"),
        ("inventory", "0023_unique_items_squashed_0031"),
    ]
    operations = [migrations.RunPython(grant_configured_group, migrations.RunPython.noop)]
