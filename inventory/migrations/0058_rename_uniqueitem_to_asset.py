"""Unique items are called assets (model Asset, field asset, subject type "asset"). Renames the model (its table,
its responsible teams' table) and the foreign keys to it, then what is stored by the old names: permission codenames
and names, the change history's subject type and changed fields, and the subject type, design and rules of label
templates (`unique_item.…` → `asset.…`; label designs still accept unique_item as another name).

With the maps app installed this depends on maps 0006, so its migrations are planned among the older inventory ones:
rolling inventory back below 0056 needs maps unapplied first, in a migrate run of its own (tests: unapply_maps)."""
import re

from django.apps import apps as installed
from django.db import migrations

from inventory.label_ids import triggers

# The label ID table's triggers name its columns (0032_label_id): off before the renames, back with the new name at
# the end of 0059 (on SQLite, adding its constraints there rebuilds the table, which drops triggers).
OLD_COLUMNS = ("item_id", "location_id", "url", "unique_item_id")
OLD_WORD = re.compile(r"\bunique_item\b")
NEW_WORD = re.compile(r"\basset\b")


def permissions(apps, old, new, old_name, new_name):
    Permission = apps.get_model("auth", "Permission")
    for permission in Permission.objects.filter(content_type__app_label="inventory", codename__contains=old):
        permission.codename = permission.codename.replace(old, new)
        permission.name = permission.name.replace(old_name, new_name)
        permission.save(update_fields=["codename", "name"])


def stored(apps, old_type, new_type, old_field, new_field, words):
    ChangeLog = apps.get_model("inventory", "ChangeLog")
    ChangeLog.objects.filter(subject_type=old_type).update(subject_type=new_type)
    for entry in ChangeLog.objects.filter(subject_type__in=("itemimage", "itemfile")).only("changes"):
        changes = [{**change, "field": new_field} if isinstance(change, dict) and change.get("field") == old_field
                   else change for change in entry.changes or []]
        if changes != entry.changes:
            entry.changes = changes
            entry.save(update_fields=["changes"])
    LocationLabelTemplate = apps.get_model("inventory", "LocationLabelTemplate")
    LocationLabelTemplate.objects.filter(subject_type=old_type).update(subject_type=new_type)
    old_word, new_text = words
    for template in LocationLabelTemplate.objects.all():
        description = old_word.sub(new_text, template.description)
        if description != template.description:
            template.description = description
            template.save(update_fields=["description"])
    LabelTemplateRule = apps.get_model("inventory", "LabelTemplateRule")
    for rule in LabelTemplateRule.objects.all():
        condition = old_word.sub(new_text, rule.condition)
        if condition != rule.condition:
            rule.condition = condition
            rule.save(update_fields=["condition"])


def triggers_off(apps, schema_editor):
    triggers.uninstall(schema_editor)


def old_triggers_on(apps, schema_editor):
    triggers.install(schema_editor, OLD_COLUMNS)


def to_asset(apps, schema_editor):
    permissions(apps, "uniqueitem", "asset", "unique item", "asset")
    stored(apps, "uniqueitem", "asset", "unique_item", "asset", (OLD_WORD, "asset"))


def to_unique_item(apps, schema_editor):
    permissions(apps, "asset", "uniqueitem", "asset", "unique item")
    stored(apps, "asset", "uniqueitem", "asset", "unique_item", (NEW_WORD, "unique_item"))


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0057_split_compartments_and_drawers"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        # The optional maps app (MAPS_ENABLED) refers to inventory.UniqueItem up to its 0006: those run first.
        *([("maps", "0006_location_size_to_location")] if installed.is_installed("maps") else []),
    ]

    operations = [
        migrations.RunPython(triggers_off, old_triggers_on),
        # Constraints and an index whose conditions or names hold the old field name: away before the renames,
        # back by their new names in 0059.
        migrations.RemoveConstraint(
            model_name="uniqueitem",
            name="unique_item_located_unless_disposed",
        ),
        migrations.RemoveConstraint(
            model_name="itemimage",
            name="itemimage_one_general_primary",
        ),
        migrations.RemoveConstraint(
            model_name="itemimage",
            name="itemimage_one_primary_per_unique_item",
        ),
        migrations.RemoveConstraint(
            model_name="labelid",
            name="label_id_status_matches_target",
        ),
        migrations.RemoveConstraint(
            model_name="labelid",
            name="label_id_one_active_per_unique_item",
        ),
        migrations.RemoveIndex(
            model_name="changelog",
            name="changelog_unique_item_idx",
        ),
        migrations.RenameModel("UniqueItem", "Asset"),
        migrations.RenameField("itemimage", "unique_item", "asset"),
        migrations.RenameField("itemfile", "unique_item", "asset"),
        migrations.RenameField("changelog", "unique_item", "asset"),
        migrations.RenameField("labelid", "unique_item", "asset"),
        migrations.RunPython(to_asset, to_unique_item),
    ]
