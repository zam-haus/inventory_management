"""The map's data in the public data export (inventory/public_export.py, docs/data-export.md)."""
import json
import shutil
import tarfile
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TransactionTestCase, override_settings

from inventory import public_export
from inventory.label_ids.testing import SETTINGS
from inventory.models import Location
from .. import plans, positions
from ..models import AssetPosition, FloorPlan, LocationShape, SurveyedPoint
from .test_geo import CENTER, local_point
from .test_positions import Building
from .test_views import png


@override_settings(**SETTINGS)
class MapExportTests(Building, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out)
        self.build()
        positions.set_location_shape(self.pallet, None, local_point(1, -1))
        positions.set_item_position(self.saw, None, local_point(1, -1.2))
        SurveyedPoint.objects.get_or_create(name="Testpunkt", defaults={"latitude": 49.5, "longitude": 11.0})
        plan = FloorPlan(level=-1, name="Werkhaus unten", notes="Von Robin Private gezeichnet",
                         created_by=get_user_model().objects.create_user(username="robinprivate"),
                         control_points=[{"pixel": [0, 0], "lonlat": list(CENTER.coords)},
                                         {"pixel": [400, 0], "lonlat": list(local_point(8, 0).coords)}])
        plan.source.save("robin-private.png", SimpleUploadedFile("robin-private.png", png()), save=False)
        self.plan = plans.save(plan)

    def export(self, target):
        call_command("export_public_data", str(target), stdout=StringIO(), stderr=StringIO())

    def test_what_the_map_shows_with_its_plans_as_shown(self):
        self.export(self.out / "export.tar")
        with tarfile.open(self.out / "export.tar") as tar:
            names = tar.getnames()
            rows = json.loads(tar.extractfile("data.json").read())
        plan, = [row["fields"] for row in rows if row["model"] == "maps.floorplan"]
        # The uploaded source, its notes and who uploaded it stay out; the plan as shown comes along.
        self.assertEqual((plan["source"], plan["notes"], plan["created_by"]), ("", "", None))
        self.assertNotIn("Robin", json.dumps(rows))
        self.assertIn(f"media/{self.plan.image.name}", names)
        self.assertTrue(all(f"media/{tile['name']}" in names for tile in self.plan.tiles))
        self.assertFalse([name for name in names if "robin-private" in name])
        exported = {row["model"] for row in rows}
        self.assertTrue({"maps.locationshape", "maps.assetposition", "maps.surveyedpoint"} <= exported)
        self.assertNotIn("maps.backgroundlayer", exported)  # each installation's own

        shape = LocationShape.objects.get(location=self.pallet)
        call_command("flush", interactive=False, verbosity=0)
        shutil.rmtree(self.media)
        call_command("import_public_data", str(self.out / "export.tar"), stdout=StringIO(), verbosity=0)
        pallet = Location.objects.get(unique_identifier=self.pallet.unique_identifier)
        imported_shape = LocationShape.objects.get(location=pallet)
        self.assertEqual((imported_shape.kind, imported_shape.geometry.wkt), (shape.kind, shape.geometry.wkt))
        self.assertTrue(AssetPosition.objects.exists())
        imported = FloorPlan.objects.get()
        self.assertTrue(imported.is_placed)
        self.assertTrue(default_storage.exists(imported.image.name))
        self.assertTrue(all(default_storage.exists(tile["name"]) for tile in imported.tiles))

    def test_a_database_without_maps_leaves_them_out(self):
        self.export(self.out / "export.tar")
        call_command("flush", interactive=False, verbosity=0)
        real = public_export.installed
        with mock.patch.object(public_export, "installed", side_effect=lambda app: app != "maps" and real(app)):
            self.assertIsNone(public_export.migration_problem(public_export.latest_migrations() + ["maps.9999_new"]))
            out = StringIO()
            call_command("import_public_data", str(self.out / "export.tar"), stdout=out, verbosity=0)
        self.assertIn("Left out", out.getvalue())
        self.assertFalse(LocationShape.objects.exists())
        self.assertFalse(FloorPlan.objects.exists())
        self.assertTrue(Location.objects.filter(unique_identifier=self.pallet.unique_identifier).exists())
