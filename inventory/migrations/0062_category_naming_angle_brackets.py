from django.db import migrations, models

# One placeholder style in namings, <…>, which the item name field fills in and selects (category_select.js);
# the metal import's categories used ‹…›.
TO_ANGLE_BRACKETS = str.maketrans("‹›", "<>")


def angle_brackets(apps, schema_editor):
    Category = apps.get_model("inventory", "Category")
    for category in Category.objects.filter(naming__regex="[‹›]"):
        category.naming = category.naming.translate(TO_ANGLE_BRACKETS)
        category.save(update_fields=["naming"])


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0061_alter_changelog_source"),
    ]

    operations = [
        migrations.AlterField(
            model_name="category",
            name="naming",
            field=models.TextField(
                blank=True,
                help_text="How items in this category are named, as a pattern with an example, e.g. “Holzschraube "
                          "&lt;Durchmesser&gt; × &lt;Länge&gt; mm[ &lt;Kopfform&gt;]: Holzschraube 4 × 40 mm "
                          "Senkkopf”: &lt;…&gt; is filled in, […] is optional. A new item gets the pattern as its name.",
                verbose_name="naming",
            ),
        ),
        migrations.RunPython(angle_brackets, migrations.RunPython.noop),
    ]
