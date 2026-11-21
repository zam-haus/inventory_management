"""Unique items are called assets (inventory 0058): their positions too (AssetPosition, field asset), with the
permission codenames and names."""
from django.db import migrations


def permissions(apps, old, new, old_name, new_name):
    Permission = apps.get_model("auth", "Permission")
    for permission in Permission.objects.filter(content_type__app_label="maps", codename__contains=old):
        permission.codename = permission.codename.replace(old, new)
        permission.name = permission.name.replace(old_name, new_name)
        permission.save(update_fields=["codename", "name"])


class Migration(migrations.Migration):

    dependencies = [
        ("maps", "0006_location_size_to_location"),
        ("inventory", "0058_rename_uniqueitem_to_asset"),
    ]

    operations = [
        migrations.RenameModel("UniqueItemPosition", "AssetPosition"),
        migrations.RenameField("assetposition", "unique_item", "asset"),
        migrations.RunPython(
            lambda apps, schema_editor: permissions(apps, "uniqueitemposition", "assetposition", "unique item", "asset"),
            lambda apps, schema_editor: permissions(apps, "assetposition", "uniqueitemposition", "asset", "unique item")),
    ]
