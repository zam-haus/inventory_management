"""Print agents of version 5: printers print at the same time, jobs can be paused and aborted (on the agent's display
or in the admin), and agents learn which labels wait for one of their printers to be loaded with them."""
import base64
import io
from unittest import mock
import json
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from inventory.models import LocationLabelTemplate

from .. import drivers, outcomes, services, simulator
from ..agent import Link, Printers, Task
from ..api import job_data
from ..devices import brother, zebra
from ..devices.io import TcpDevice
from ..devices.run import Control, run_job
from ..models import LabelStock, Medium, Printer, PrintJob, Ribbon, ribbon_problem
from .helpers import SETTINGS, SimulatedPrinters, labels, outcome_key
from .test_agent import create_agent, usb_zebra
from .test_dialog import InventoryData


@override_settings(**SETTINGS)
class PollTests(InventoryData, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_inventory()
        cls.agent, cls.token = create_agent()
        cls.zebra, cls.labels = usb_zebra(cls.agent)
        cls.zebra.is_active, cls.zebra.loaded_medium = True, cls.labels.stock
        cls.zebra.save()
        cls.brother = Printer.objects.create(name="P-touch USB", slug="ptouch-usb", uid="usb-04f9-2060-B1",
                                             language="ptouch", model="E550W", dpi=180, transport="agent",
                                             agent=cls.agent)
        cls.tape = labels(cls.brother, name="12 mm", ptouch_tape=12)

    def post(self, name, data, token=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), json.dumps(data), content_type="application/json",
                                headers={"Authorization": f"Bearer {token or self.token}"})

    def poll(self, busy=(), printing=None, held=None, recent=False):
        return self.post("print_agent_poll", {"version": "6.0", "hostname": "pi", "printers": {}, "busy": list(busy),
                                              "printing": printing or {},
                                              **({"held": list(held)} if held is not None else {}),
                                              **({"recent": True} if recent else {})}).json()

    def queue(self, printer, medium):
        return services.submit(printer=printer, medium=medium, layout_key="test", subject_type="printer",
                               subjects=[printer])

    def test_a_job_for_each_free_printer(self):
        first, second = self.queue(self.zebra, self.labels), self.queue(self.zebra, self.labels)
        on_tape = self.queue(self.brother, self.tape)
        answer = self.poll()
        self.assertEqual(sorted(job["id"] for job in answer["jobs"]), [first.pk, on_tape.pk])
        self.assertEqual(self.poll(busy=[self.zebra.uid])["jobs"], [])  # still printing the first
        self.assertEqual([job["id"] for job in self.poll()["jobs"]], [second.pk])
        ribbons = answer["printers"][self.zebra.uid].pop("ribbons")
        media = answer["printers"][self.zebra.uid].pop("media")  # Zebra labels on hand (also those of migration 0002)
        self.assertIn({"id": self.labels.pk, "name": "57 × 32", "ribbon_change": False}, media)
        self.assertEqual([ribbon["name"] for ribbon in ribbons], [
            "wax ribbon 110 mm, schwarz", "wax/resin ribbon 110 mm, schwarz", "resin ribbon 110 mm, schwarz",
            "wax ribbon 110 mm, rot", "wax/resin ribbon 110 mm, rot", "resin ribbon 110 mm, rot"])  # migration 0005
        self.assertEqual(answer["printers"][self.zebra.uid], {
            "name": "Zebra USB", "active": True, "language": "zpl", "check_status": True, "offset_x": 0, "offset_y": 0,
            "thermal_transfer": True, "loaded": self.labels.pk,
            "ribbon": None, "ribbon_problem": ""})
        self.assertNotIn("media", answer["printers"][self.brother.uid])  # a Brother reports its tape itself

    def test_a_long_queue_of_one_printer_does_not_hide_the_others_jobs(self):
        backlog = [self.queue(self.zebra, self.labels) for _number in range(60)]
        on_tape = self.queue(self.brother, self.tape)
        self.assertEqual(sorted(job["id"] for job in self.poll()["jobs"]), [backlog[0].pk, on_tape.pk])

    def test_a_held_printer_goes_on_from_the_admin(self):
        self.assertEqual(self.poll(busy=[self.zebra.uid], held=[self.zebra.uid])["printer_commands"], {})
        self.zebra.refresh_from_db()
        self.assertIsNotNone(self.zebra.held_at)
        with self.assertRaisesMessage(services.PrintError, "P-touch USB is not held."):
            services.resume_printer(self.brother)
        services.resume_printer(self.zebra)
        self.assertEqual(self.poll(busy=[self.zebra.uid], held=[self.zebra.uid])["printer_commands"],
                         {self.zebra.uid: "resume"})
        self.poll()  # an agent before 5.1 (no "held") changes nothing
        self.assertEqual(self.poll(held=[])["printer_commands"], {})
        self.zebra.refresh_from_db()
        self.assertEqual((self.zebra.held_at, self.zebra.resume_requested), (None, False))

    def test_jobs_held_by_the_agent_keep_their_lease(self):
        job = self.queue(self.zebra, self.labels)
        self.poll()
        PrintJob.objects.filter(pk=job.pk).update(claimed_at=timezone.now() - timedelta(seconds=170))
        self.poll(busy=[self.zebra.uid], printing={str(job.pk): {"printer": self.zebra.uid, "paused": True}})
        job.refresh_from_db()
        self.assertGreater(job.claimed_at, timezone.now() - timedelta(seconds=5))
        self.assertEqual((job.status, job.message), ("processing", "Paused on the print agent."))
        self.poll(busy=[self.zebra.uid], printing={str(job.pk): {"printer": self.zebra.uid, "paused": False}})
        job.refresh_from_db()
        self.assertEqual((job.paused_at, job.message), (None, "printing"))

    def test_commands_from_the_admin_until_carried_out(self):
        job = self.queue(self.zebra, self.labels)
        self.poll()
        printing = {str(job.pk): {"printer": self.zebra.uid, "paused": False}}
        self.assertIn("gets the command “pause”", services.control(job, "pause"))
        self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {str(job.pk): "pause"})
        self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {str(job.pk): "pause"})  # not yet
        printing[str(job.pk)]["paused"] = True
        self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {})
        services.control(job, "resume")
        self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {str(job.pk): "resume"})
        services.control(job, "abort")
        self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {str(job.pk): "abort"})
        self.post("print_agent_result", {"status": "failed", "code": "aborted", "detail": {"by": "server"}}, pk=job.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.message), ("failed", "The print was aborted."))
        self.assertEqual(self.poll()["commands"], {})
        with self.assertRaisesMessage(services.PrintError, "is failed"):
            services.control(job, "pause")

    def test_an_abort_given_while_a_pause_is_carried_out_is_not_lost(self):
        job = self.queue(self.zebra, self.labels)
        self.poll()
        services.control(job, "pause")
        original = services.still_processing

        def abort_meanwhile(job_):
            # The admin aborts between reading the job and taking back the pause it carried out.
            PrintJob.objects.filter(pk=job_.pk).update(command="abort")
            return original(job_)

        printing = {str(job.pk): {"printer": self.zebra.uid, "paused": True}}
        with mock.patch.object(services, "still_processing", side_effect=abort_meanwhile):
            self.assertEqual(self.poll([self.zebra.uid], printing)["commands"], {str(job.pk): "abort"})
        job.refresh_from_db()
        self.assertEqual(job.command, "abort")

    def test_a_result_after_the_lease_ran_out_still_counts(self):
        """The agent was offline, or could not report in time: what really happened wins."""
        job = self.queue(self.zebra, self.labels)
        self.poll()
        PrintJob.objects.filter(pk=job.pk).update(claimed_at=timezone.now() - timedelta(hours=1))
        services.expire_stale()
        job.refresh_from_db()
        self.assertEqual((job.status, job.code), ("failed", "lease_expired"))
        self.assertEqual(self.post("print_agent_result", {"status": "done"}, pk=job.pk).status_code, 200)
        job.refresh_from_db()
        self.assertEqual((job.status, job.code), ("done", ""))
        # Only once: then it is refused for good, as any other finished job.
        self.assertEqual(self.post("print_agent_result", {"status": "failed"}, pk=job.pk).status_code, 409)

    def test_a_malformed_result_is_taken_as_far_as_it_goes(self):
        job = self.queue(self.zebra, self.labels)
        self.poll()
        response = self.post("print_agent_result", {"status": "done", "printer_status": "broken", "detail": [1],
                                                    "code": 5}, pk=job.pk)
        self.assertEqual(response.status_code, 200)
        job.refresh_from_db()
        self.assertEqual((job.status, job.code, job.detail), ("done", "", {}))
        self.assertEqual(self.post("print_agent_result", ["done"], pk=job.pk).status_code, 400)  # no object

    def test_jobs_are_not_left_claimed_by_a_poll_that_failed(self):
        job = self.queue(self.zebra, self.labels)
        with mock.patch("label_printing.agent_display.offered_jobs", side_effect=RuntimeError("broken")), \
                self.assertRaises(RuntimeError):
            self.poll()
        job.refresh_from_db()
        self.assertEqual(job.status, "waiting")
        self.assertEqual([entry["id"] for entry in self.poll()["jobs"]], [job.pk])

    def test_jobs_not_printed_yet_are_aborted_at_once(self):
        job = self.queue(self.zebra, self.labels)
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        response = self.client.post(reverse("admin:label_printing_printjob_changelist"),
                                    {"action": "abort", "_selected_action": [job.pk]}, follow=True)
        self.assertContains(response, f"Job {job.pk} aborted before it was printed.")
        job.refresh_from_db()
        self.assertEqual((job.status, job.code, job.payload), ("failed", "aborted", None))
        self.assertEqual(self.poll()["jobs"], [])
        network = Printer.objects.create(name="Netz", slug="netz", language="zpl", host="192.0.2.1")
        job = PrintJob.objects.create(printer=network, layout_key="test", subject_type="printer",
                                      status=PrintJob.Status.PROCESSING)
        with self.assertRaisesMessage(services.PrintError, "cannot be stopped"):
            services.control(job, "abort")

    def test_labels_waiting_for_a_printer_with_other_labels(self):
        """The agent's display says which labels to put into which printer; on a Zebra, it sets them as loaded."""
        small = labels(self.zebra, name="60 × 30", width_mm=60, height_mm=30)
        found = {outcome.key: outcome for outcome in outcomes.outcomes("location")}
        job = services.submit_outcome(found[outcome_key("location", "60x30")], subject_type="location",
                                      subjects=[self.part], wait=True)
        services.submit_outcome(found[outcome_key("location", "60x30")], subject_type="location",
                                subjects=[self.part], wait=True)
        answer = self.poll()
        self.assertEqual(answer["waiting"], [{"printer": self.zebra.uid, "printers": [self.zebra.uid],
                                              "medium": small.pk, "material": "60 × 30",
                                              "loaded": "57 × 32", "jobs": 2,
                                              "ribbon_problem": "", "ribbon_out": "", "ribbon_in": ""}])
        other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_poll", {"version": "6.0", "busy": []}, token=other_token)
                         .json()["waiting"], [])
        self.assertEqual(self.post("print_agent_loaded", {"printer": self.zebra.uid, "medium": small.pk},
                                   token=other_token).status_code, 404)
        self.assertEqual(self.post("print_agent_loaded", {"printer": self.zebra.uid, "medium": self.tape.pk})
                         .status_code, 400)
        self.assertEqual(self.post("print_agent_loaded", {"printer": self.zebra.uid, "medium": small.pk}).json(),
                         {"ok": True, "ribbon_problem": ""})
        job.refresh_from_db()
        self.assertEqual((job.status, job.printer), ("waiting", None))  # until the Zebra takes it
        answer = self.poll()
        self.assertEqual(([entry["id"] for entry in answer["jobs"]], answer["waiting"]), ([job.pk], []))
        self.assertEqual(answer["printers"][self.zebra.uid]["loaded"], small.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.printer, job.medium), ("processing", self.zebra, small.stock))

    def test_waiting_jobs_the_display_shows_extends_and_cancels(self):
        labels(self.zebra, name="60 × 30", width_mm=60, height_mm=30)
        found = {outcome.key: outcome for outcome in outcomes.outcomes("location")}
        job = services.submit_outcome(found[outcome_key("location", "60x30")], subject_type="location",
                                      subjects=[self.part], wait=True)  # the Zebra takes them, but has 57 × 32
        offered, = self.poll()["offered"]
        self.assertEqual((offered["id"], offered["printer"], offered["subject"], offered["material"]),
                         (job.pk, self.zebra.uid, str(self.part), "60 × 30"))
        self.assertTrue(0 < offered["expires_in"] <= settings.PRINT_WAIT_MAX)
        other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_extend", {}, token=other_token, pk=job.pk).status_code, 404)
        extended = self.post("print_agent_extend", {}, pk=job.pk).json()
        self.assertTrue(settings.PRINT_WAIT_MAX < extended["expires_in"] <= 2 * settings.PRINT_WAIT_MAX)
        self.assertEqual(self.post("print_agent_cancel", {}, pk=job.pk).json(), {"ok": True})
        job.refresh_from_db()
        self.assertEqual((job.status, job.code, job.detail), ("failed", "aborted", {"by": "display"}))
        self.assertEqual(self.poll()["offered"], [])
        self.assertEqual(self.post("print_agent_cancel", {}, pk=job.pk).status_code, 404)

    def test_jobs_for_labels_no_printer_has_are_offered_too(self):
        """Labels no printer has, loaded or on hand (18 mm tape): offered on one of the agent's printers that takes
        them, to put them in there."""
        template = LocationLabelTemplate.objects.create(
            name="Ort 18", description="label height 18\ntext {{ location.unique_identifier }}")
        found = {outcome.key: outcome for outcome in outcomes.outcomes("location")}
        self.assertEqual(found[f"design:{template.pk}"].targets, [])
        job = services.submit_outcome(found[f"design:{template.pk}"], subject_type="location", subjects=[self.part],
                                      wait=True)
        offered, = self.poll()["offered"]
        self.assertEqual((offered["id"], offered["printer"]), (job.pk, self.brother.uid))
        self.assertTrue(offered["label"].startswith("Ort 18 ("))
        self.assertIn("18", offered["material"])  # the template's labels in words
        # the Brother has 12 mm tape in it: its display says to change it
        self.brother.remember_status({"media_width_mm": 12, "tape_color": "weiß", "text_color": "schwarz"})
        waiting, = self.poll()["waiting"]
        self.assertEqual((waiting["printer"], waiting["printers"], waiting["loaded"], waiting["material"],
                          waiting["jobs"]), (self.brother.uid, [self.brother.uid], "12 mm", offered["material"], 1))
        # another Brother of the agent that takes 18 mm tape: either will do
        other = Printer.objects.create(name="P-touch Zwei", slug="ptouch-zwei", uid="usb-04f9-2061-B2",
                                       language="ptouch", model="P700", dpi=180, transport="agent", agent=self.agent)
        self.assertEqual(self.poll()["offered"][0]["printers"], [self.brother.uid])  # not connected yet
        other.remember_status({"media_width_mm": 24, "tape_color": "weiß", "text_color": "schwarz"})
        answer = self.poll()
        self.assertEqual(answer["offered"][0]["printers"], [self.brother.uid, other.uid])
        self.assertEqual(answer["waiting"][0]["printers"], [self.brother.uid, other.uid])
        Printer.objects.filter(pk__in=[self.brother.pk, other.pk]).update(is_active=False)  # none takes them now
        self.assertEqual(self.poll()["offered"], [])

    def test_finished_jobs_shown_with_previews_and_printed_again(self):
        """The display's job list goes on with the last finished jobs (asked for), each with previews of its labels
        and printed again from there: a test label as one, a job that expired back into the queue."""
        test = self.queue(self.zebra, self.labels)
        labels(self.zebra, name="60 × 30", width_mm=60, height_mm=30)
        found = {outcome.key: outcome for outcome in outcomes.outcomes("location")}
        expired = services.submit_outcome(found[outcome_key("location", "60x30")], subject_type="location",
                                          subjects=[self.part], copies=2, wait=True)
        now = timezone.now()
        PrintJob.objects.filter(pk=test.pk).update(status="done", finished_at=now - timedelta(minutes=5))
        PrintJob.objects.filter(pk=expired.pk).update(status="expired", finished_at=now)
        self.assertNotIn("recent", self.poll())  # only when asked for
        recent = self.poll(recent=True)["recent"]
        self.assertEqual([(entry["id"], entry["status"], entry["printer"]) for entry in recent],
                         [(expired.pk, "expired", ""), (test.pk, "done", self.zebra.uid)])
        self.assertTrue(299 <= recent[1]["age"] <= 302)

        detail = self.post("print_agent_job_detail", {}, pk=expired.pk).json()
        self.assertEqual((detail["job"]["id"], detail["problem"], len(detail["labels"])), (expired.pk, "", 1))
        self.assertEqual((detail["labels"][0]["subject"], detail["labels"][0]["count"]), (str(self.part), 2))
        image = Image.open(io.BytesIO(base64.b64decode(detail["labels"][0]["image"])))
        self.assertEqual(image.height, 110)  # small enough for the display (60 × 30: wider than high)
        other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_job_detail", {}, token=other_token, pk=test.pk).status_code, 404)
        self.assertEqual(self.post("print_agent_reprint", {}, token=other_token, pk=test.pk).status_code, 404)

        again = PrintJob.objects.get(pk=self.post("print_agent_reprint", {}, pk=test.pk).json()["job"])
        self.assertEqual((again.layout_key, again.printer, again.status), ("test", self.zebra, "waiting"))
        queued = PrintJob.objects.get(pk=self.post("print_agent_reprint", {}, pk=expired.pk).json()["job"])
        self.assertEqual((queued.outcome, queued.printer, queued.copies, queued.status, queued.request),
                         (expired.outcome, None, 2, "waiting", expired.request))
        # Checked as every new job (services.new_job): no more copies than allowed now.
        with override_settings(PRINT_MAX_COPIES=1):
            refused = self.post("print_agent_reprint", {}, pk=expired.pk)
        self.assertEqual((refused.status_code, refused.json()["error"]), (400, "Print between 1 and 1 copies."))

    def test_offsets_set_on_the_display(self):
        self.assertEqual(self.post("print_agent_offsets", {"printer": self.zebra.uid, "offset_x": 4, "offset_y": -8})
                         .json(), {"ok": True})
        self.zebra.refresh_from_db()
        self.assertEqual((self.zebra.offset_x, self.zebra.offset_y), (4, -8))
        printers = self.poll()["printers"]
        self.assertEqual((printers[self.zebra.uid]["offset_x"], printers[self.zebra.uid]["offset_y"]), (4, -8))
        self.assertEqual(self.post("print_agent_offsets", {"printer": self.zebra.uid, "offset_x": "4", "offset_y": 0})
                         .status_code, 400)
        self.brother.remember_status({"media_width_mm": 12, "tape_color": "weiß", "text_color": "schwarz"})
        self.assertIn("TZe-231", self.poll()["printers"][self.brother.uid]["tapes"])

    def test_printers_renamed_and_activated_on_the_display(self):
        Printer.objects.filter(pk=self.brother.pk).update(is_active=False)  # found by the agent, not printed on yet
        answer = self.post("print_agent_printer_settings",
                           {"printer": self.brother.uid, "name": "  P-touch   Werkstatt ", "active": True}).json()
        self.assertEqual(answer, {"ok": True, "name": "P-touch Werkstatt", "active": True, "todo": ""})
        self.brother.refresh_from_db()
        self.assertEqual((self.brother.name, self.brother.is_active), ("P-touch Werkstatt", True))
        settings = self.poll()["printers"][self.brother.uid]
        self.assertEqual((settings["name"], settings["active"]), ("P-touch Werkstatt", True))

        answer = self.post("print_agent_printer_settings", {"printer": self.brother.uid, "active": False}).json()
        self.assertEqual((answer["name"], answer["active"]), ("P-touch Werkstatt", False))
        self.assertFalse(Printer.objects.get(pk=self.brother.pk).is_active)

        for data in ({"name": "   "}, {"name": "x" * 65}, {"name": 5}, {"active": "yes"}, {"name": "", "active": True}):
            response = self.post("print_agent_printer_settings", {"printer": self.brother.uid, **data})
            self.assertEqual(response.status_code, 400, data)
        self.brother.refresh_from_db()  # nothing of a refused request is kept
        self.assertEqual((self.brother.name, self.brother.is_active), ("P-touch Werkstatt", False))

    def test_activating_on_the_display_checks_the_printer_as_the_admin_does(self):
        Printer.objects.filter(pk=self.brother.pk).update(model="", is_active=False)  # a PT-…BT without its model
        response = self.post("print_agent_printer_settings", {"printer": self.brother.uid, "active": True})
        self.assertEqual(response.status_code, 400)
        self.assertIn("E550W", response.json()["error"])  # choose one of the models (in the admin)
        self.assertFalse(Printer.objects.get(pk=self.brother.pk).is_active)
        # active, but still to be done before it prints: the labels in a Zebra
        Printer.objects.filter(pk=self.zebra.pk).update(is_active=False, loaded_medium=None)
        answer = self.post("print_agent_printer_settings", {"printer": self.zebra.uid, "active": True}).json()
        self.assertEqual((answer["active"], answer["todo"]),
                         (True, "Set the labels loaded in it on the print agent's display."))

    def test_only_the_agents_own_printers_are_set_on_its_display(self):
        other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_printer_settings", {"printer": self.zebra.uid, "name": "Meiner"},
                                   token=other_token).status_code, 404)
        # once the agent's, now printed on by the server
        Printer.objects.filter(pk=self.brother.pk).update(transport="network", host="192.0.2.5")
        self.assertEqual(self.post("print_agent_printer_settings", {"printer": self.brother.uid, "active": True})
                         .status_code, 404)
        self.assertEqual(Printer.objects.get(pk=self.zebra.pk).name, self.zebra.name)

    def test_test_and_calibration_labels_asked_for_on_the_display(self):
        response = self.post("print_agent_own_label", {"printer": self.zebra.uid, "label": "calibration"})
        job = PrintJob.objects.get(pk=response.json()["job"])
        self.assertEqual((job.printer, job.medium, job.layout_key, job.status, job.payload),
                         (self.zebra, None, "calibration", "waiting", None))  # drawn when the Zebra takes it
        small = labels(self.zebra, name="60 × 30", width_mm=60, height_mm=30)
        Printer.objects.filter(pk=self.zebra.pk).update(loaded_medium=small.stock)  # labels changed meanwhile
        self.assertEqual([entry["id"] for entry in self.poll()["jobs"]], [job.pk])
        job.refresh_from_db()
        self.assertEqual((job.status, job.medium, job.snapshot[0]["medium"]), ("processing", small.stock, "60 × 30"))
        self.assertEqual(self.post("print_agent_own_label", {"printer": self.zebra.uid, "label": "x"}).json(),
                         {"error": "Unknown layout."})
        other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_own_label", {"printer": self.zebra.uid, "label": "test"},
                                   token=other_token).status_code, 404)
        LabelStock.objects.filter(language="ptouch").update(in_stock=False)  # and no tape reported
        response = self.post("print_agent_own_label", {"printer": self.brother.uid, "label": "test"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("It takes no label material on hand.", response.json()["error"])


@override_settings(**SETTINGS)
class RibbonTests(TestCase):
    """Ribbons are changed in a Zebra like its labels; whether one suits the labels is told by material."""

    @classmethod
    def setUpTestData(cls):
        cls.agent, cls.token = create_agent()
        cls.zebra, cls.labels = usb_zebra(cls.agent)
        cls.paper = LabelStock.objects.create(language="zpl", name="70x32 Papier", width_mm=70, height_mm=32,
                                              method="transfer", ribbon="wax", material="Papier")
        cls.polyester = LabelStock.objects.create(language="zpl", name="105x52 Polyester", width_mm=105,
                                                  height_mm=52, method="transfer", ribbon="resin",
                                                  background_color="gelb")
        cls.wax = Ribbon.objects.create(material="wax", width_mm=84)
        cls.resin = Ribbon.objects.create(material="resin", width_mm=111)
        cls.polyester.name = "105 × 52 gelb"
        cls.polyester.save()
        Printer.objects.filter(pk=cls.zebra.pk).update(is_active=True, loaded_medium=cls.polyester, loaded_ribbon=cls.wax)

    def on_polyester(self):
        return Medium(Printer.objects.select_related("loaded_ribbon").get(pk=self.zebra.pk), self.polyester)

    def post(self, name, data):
        return self.client.post(reverse(name), json.dumps(data), content_type="application/json",
                                headers={"Authorization": f"Bearer {self.token}"})

    def test_kinds_that_suit(self):
        kinds = {"wax": Ribbon(material="wax", width_mm=80), "wax_resin": Ribbon(material="wax_resin", width_mm=80),
                 "resin": Ribbon(material="resin", width_mm=80)}
        media = {needed: LabelStock.objects.create(
            language="zpl", name=needed, width_mm=50, height_mm=30, method="transfer", ribbon=needed)
            for needed in kinds}
        fits = {(needed, kind) for needed in kinds for kind, ribbon in kinds.items()
                if not ribbon_problem(media[needed], ribbon)}
        self.assertEqual(fits, {("wax", "wax"), ("wax", "wax_resin"), ("wax_resin", "wax_resin"),
                                ("wax_resin", "resin"), ("resin", "resin")})
        direct = LabelStock.objects.create(language="zpl", name="direkt", width_mm=50, height_mm=30, method="direct")
        self.assertEqual(ribbon_problem(direct, kinds["wax"]), "")
        self.assertEqual(ribbon_problem(LabelStock(name="ohne Verfahren"), kinds["wax"]), "")  # not known: no warning
        self.assertEqual(ribbon_problem(self.polyester, None), "")
        self.assertEqual(ribbon_problem(self.polyester, self.wax), "The ribbon does not suit the labels: "
                         "105 × 52 gelb need a resin ribbon, the loaded one is a wax ribbon 84 mm, schwarz.")

    def test_a_zebra_prints_in_the_colour_of_its_ribbon(self):
        from inventory.models import LocationLabelTemplate
        from ..layouts.designs import stock_matches

        medium = self.on_polyester()
        self.assertEqual(medium.colours(), ("schwarz", "gelb"))
        red = Ribbon.objects.create(material="resin", width_mm=111, color="rot")
        Printer.objects.filter(pk=self.zebra.pk).update(loaded_ribbon=red)
        medium = self.on_polyester()
        self.assertEqual(medium.colours(), ("rot", "gelb"))
        red_on_yellow = LocationLabelTemplate(name="Warnung", print_color="rot", background_color="gelb")
        black_on_yellow = LocationLabelTemplate(name="Schild", print_color="schwarz", background_color="gelb")
        self.assertEqual((stock_matches(red_on_yellow, medium), stock_matches(black_on_yellow, medium)), (True, False))
        direct = LabelStock.objects.create(language="zpl", name="Thermo", width_mm=50, height_mm=30, method="direct",
                                           background_color="weiß")
        self.assertEqual(labels(medium.printer, save=False, stock=direct, name="T").colours(), ("", "weiß"))
        Printer.objects.filter(pk=self.zebra.pk).update(loaded_ribbon=None)
        self.assertEqual(self.on_polyester().colours(), ("", "gelb"))  # print: not known

    def test_the_agent_hears_of_it_and_sets_another(self):
        answer = self.post("print_agent_poll", {"version": "6.0", "busy": []}).json()["printers"][self.zebra.uid]
        ours = [ribbon for ribbon in answer["ribbons"] if ribbon["id"] in (self.wax.pk, self.resin.pk)]
        self.assertEqual((ours, answer["ribbon"]), (
            [{"id": self.wax.pk, "name": "wax ribbon 84 mm, schwarz"},
             {"id": self.resin.pk, "name": "resin ribbon 111 mm, schwarz"}], self.wax.pk))
        self.assertIn("need a resin ribbon", answer["ribbon_problem"])
        self.assertEqual(self.post("print_agent_ribbon", {"printer": self.zebra.uid, "ribbon": 999}).status_code, 400)
        self.assertEqual(self.post("print_agent_ribbon", {"printer": "other", "ribbon": None}).status_code, 404)
        self.assertEqual(self.post("print_agent_ribbon", {"printer": self.zebra.uid, "ribbon": self.resin.pk}).json(),
                         {"ok": True, "ribbon_problem": ""})
        self.assertEqual(Printer.objects.get(pk=self.zebra.pk).loaded_ribbon, self.resin)
        self.post("print_agent_ribbon", {"printer": self.zebra.uid, "ribbon": None})
        self.assertIsNone(Printer.objects.get(pk=self.zebra.pk).loaded_ribbon)

    def test_not_printed_with_a_ribbon_that_does_not_suit(self):
        from ..models import PrintAgent, suitable_ribbon

        PrintAgent.objects.filter(pk=self.agent.pk).update(last_seen=timezone.now())
        medium = self.on_polyester()  # needs a resin ribbon, a wax ribbon is in
        reason, missing = outcomes.unavailable(medium.printer, medium)
        self.assertEqual((missing, "need a resin ribbon" in reason), ("material", True))
        with self.assertRaisesMessage(services.PrintError, "need a resin ribbon"):
            services.print_own_label(medium.printer, "test")
        narrow = Ribbon.objects.create(material="resin", width_mm=100)
        self.assertEqual(ribbon_problem(self.polyester, narrow),
                         "The ribbon (100 mm) is narrower than the labels 105 × 52 gelb (105 mm).")
        suitable = suitable_ribbon(self.polyester)  # resin, at least as wide, the narrowest of them (catalog: 110)
        self.assertEqual((suitable.material, suitable.width_mm), ("resin", 110))
        self.assertIsNone(suitable_ribbon(LabelStock(name="direkt", method="direct")))
        # Labels set as loaded on the display: whether the ribbon in it suits them
        self.assertEqual(self.post("print_agent_loaded", {"printer": self.zebra.uid, "medium": self.paper.pk}).json(),
                         {"ok": True, "ribbon_problem": ""})  # paper takes the wax ribbon
        self.assertIn("need a resin ribbon", self.post("print_agent_loaded", {
            "printer": self.zebra.uid, "medium": self.polyester.pk}).json()["ribbon_problem"])
        Printer.objects.filter(pk=self.zebra.pk).update(loaded_ribbon=self.resin)
        medium = self.on_polyester()
        self.assertEqual(outcomes.unavailable(medium.printer, medium), ("", ""))

    def test_admin_warns(self):
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        response = self.client.get(reverse("admin:label_printing_printer_changelist"))
        self.assertContains(response, "<strong>⚠ The ribbon does not suit the labels")
        self.assertContains(self.client.get(reverse("admin:label_printing_ribbon_changelist")), "Zebra USB")


@override_settings(**SETTINGS)
class AgentControlTests(SimulatedPrinters, LiveServerTestCase):
    """The agent with the live test server and fake printers: printing in parallel, pausing and aborting."""

    def setUp(self):
        super().setUp()
        self.printers = Printers([
            {"uid": "zebra-lan", "device": f"tcp://127.0.0.1:{self.zebra_server.port}", "language": "zpl",
             "dpi": 203},
            {"uid": "ptouch-lan", "device": f"tcp://127.0.0.1:{self.brother_server.port}", "language": "ptouch",
             "model": "E550W", "dpi": 180},
        ], find=lambda: [])
        self.agent, token = create_agent("pi-lager")
        self.link = Link({"url": self.live_server_url, "token": token}, self.printers,
                         {"poll_interval": 0, "report_interval": 60}, "pi-test")
        self.printers.scan()
        self.link.poll_once()  # reports both printers
        self.zebra = Printer.objects.get(uid="zebra-lan")
        self.labels = labels(self.zebra, name="57 × 32", width_mm=57, height_mm=32)
        self.brother = Printer.objects.get(uid="ptouch-lan")
        self.tape = labels(self.brother, name="12 mm", ptouch_tape=12)
        Printer.objects.filter(pk__in=[self.zebra.pk, self.brother.pk]).update(is_active=True)
        Printer.objects.filter(pk=self.zebra.pk).update(loaded_medium=self.labels.stock)

    def queue(self, printer, medium):
        printer.refresh_from_db()
        return services.submit(printer=printer, medium=medium, layout_key="test", subject_type="printer",
                               subjects=[printer])

    def held_task(self, job, uid="zebra-lan"):
        """The job taken by the agent's printer and waiting in it, held."""
        self.assertEqual(services.take(Printer.objects.get(uid=uid), self.agent.name, self.agent), job)
        job.refresh_from_db()
        self.printers.spooler(uid).pause()
        self.printers.submit(Task(self.link, job_data(job)))

    def test_printers_print_at_the_same_time(self):
        jobs = [self.queue(self.zebra, self.labels), self.queue(self.brother, self.tape)]
        self.assertTrue(self.link.poll_once())  # both in one poll
        self.printers.wait_idle()
        self.assertEqual([PrintJob.objects.get(pk=job.pk).status for job in jobs], ["done", "done"])
        self.assertEqual((len(self.zebra_output.printed), len(self.brother_output.printed)), (1, 1))

    def test_a_held_printer_gets_no_jobs(self):
        job = self.queue(self.zebra, self.labels)
        self.printers.spooler("zebra-lan").pause()  # on the display
        self.assertFalse(self.link.poll_once())
        self.assertEqual(PrintJob.objects.get(pk=job.pk).status, "waiting")
        self.printers.resume("zebra-lan")
        self.assertTrue(self.link.poll_once())
        self.printers.wait_idle()
        self.assertEqual(PrintJob.objects.get(pk=job.pk).status, "done")

    def test_pausing_all_holds_also_printers_that_have_not_printed_yet(self):
        job = self.queue(self.zebra, self.labels)
        self.printers.pause()  # button 4 on the display, before either printer printed
        self.assertEqual(self.printers.busy(), ["ptouch-lan", "zebra-lan"])
        self.assertFalse(self.link.poll_once())
        self.assertEqual(PrintJob.objects.get(pk=job.pk).status, "waiting")

    def test_abort_on_the_display(self):
        job = self.queue(self.zebra, self.labels)
        self.held_task(job)
        self.link.poll_once()
        job.refresh_from_db()
        self.assertEqual(job.message, "Paused on the print agent.")
        self.printers.abort("zebra-lan")
        job.refresh_from_db()
        self.assertEqual((job.status, job.code, job.detail), ("failed", "aborted", {"by": "display"}))
        self.assertEqual(self.zebra_output.printed, [])

    def test_commands_from_the_admin(self):
        job = self.queue(self.zebra, self.labels)
        self.held_task(job)
        services.control(job, "resume")
        self.link.poll_once()
        self.printers.wait_idle()
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        job = self.queue(self.zebra, self.labels)
        self.held_task(job)
        self.link.poll_once()
        services.control(job, "abort")
        self.link.poll_once()
        job.refresh_from_db()
        self.assertEqual((job.status, job.code, job.detail), ("failed", "aborted", {"by": "server"}))

    def test_a_printer_held_by_a_job_aborted_since_goes_on_from_the_admin(self):
        job = self.queue(self.zebra, self.labels)
        self.held_task(job)  # as if paused from the admin
        self.link.poll_once()
        services.control(job, "abort")
        self.link.poll_once()
        self.zebra.refresh_from_db()
        self.assertIsNotNone(self.zebra.held_at)  # held still, without any job
        later = self.queue(self.zebra, self.labels)
        services.resume_printer(self.zebra)
        self.link.poll_once()  # goes on
        self.assertTrue(self.link.poll_once())  # and gets the next job
        self.printers.wait_idle()
        self.assertEqual(PrintJob.objects.get(pk=later.pk).status, "done")
        self.link.poll_once()
        self.zebra.refresh_from_db()
        self.assertEqual((self.zebra.held_at, self.zebra.resume_requested), (None, False))

    def test_the_display_sets_the_labels_loaded_in_a_zebra(self):
        small = labels(self.zebra, name="60 × 30", width_mm=60, height_mm=30)
        self.link.poll_once()
        self.assertIn({"id": small.pk, "name": "60 × 30", "ribbon_change": False},
                      self.link.settings["zebra-lan"]["media"])
        self.assertTrue(self.link.set_loaded("zebra-lan", small.pk))
        self.assertEqual(Printer.objects.get(pk=self.zebra.pk).loaded_medium, small.stock)
        self.assertFalse(self.link.set_loaded("zebra-lan", self.tape.pk))
        ribbon = Ribbon.objects.create(material="resin", width_mm=60)
        self.assertTrue(self.link.set_ribbon("zebra-lan", ribbon.pk))
        self.assertEqual((Printer.objects.get(pk=self.zebra.pk).loaded_ribbon, self.link.settings["zebra-lan"]["ribbon"]),
                         (ribbon, ribbon.pk))

    def test_the_display_renames_and_activates_a_printer(self):
        self.link.poll_once()
        self.assertEqual(self.link.set_printer("ptouch-lan", name="P-touch Lager"), ("", ""))
        self.assertEqual(Printer.objects.get(pk=self.brother.pk).name, "P-touch Lager")
        self.assertEqual(self.link.settings["ptouch-lan"]["name"], "P-touch Lager")  # before the next poll
        self.assertEqual(self.link.set_printer("ptouch-lan", active=False), ("", ""))
        self.assertFalse(Printer.objects.get(pk=self.brother.pk).is_active)
        self.assertFalse(self.link.settings["ptouch-lan"]["active"])
        todo, problem = self.link.set_printer("ptouch-lan", name="")
        self.assertEqual((todo, problem), ("", "Give the printer a name."))
        self.assertEqual(self.link.set_printer("unknown", active=True), ("", "not a printer of this agent"))

    def test_the_display_asks_for_a_test_label(self):
        self.assertEqual(self.link.print_own_label("ptouch-lan", "test"), "")
        self.assertTrue(self.link.poll_once())
        self.printers.wait_idle()
        self.assertEqual(PrintJob.objects.get().status, "done")
        self.assertEqual(len(self.brother_output.printed), 1)
        Printer.objects.filter(pk=self.brother.pk).update(is_active=False)
        self.assertNotEqual(self.link.print_own_label("ptouch-lan", "test"), "")  # switched off in the admin


@override_settings(**SETTINGS)
class PauseAndAbortTests(SimulatedPrinters, SimpleTestCase):
    """run_job with a control: the data goes out label by label, a paused job waits, an aborted one stops."""

    def run_in_thread(self, *args, **kwargs):
        results = []
        thread = threading.Thread(target=lambda: results.append(run_job(*args, **kwargs)))
        thread.start()
        return thread, results

    def zebra(self):
        return TcpDevice("127.0.0.1", self.zebra_server.port)

    def test_zebra_pauses_and_goes_on(self):
        control = Control()
        control.pause()
        thread, results = self.run_in_thread(self.zebra(), "zpl", b"^XA^FDa^FS^XZ^XA^FDb^FS^XZ", pages=2,
                                             timeout=5, control=control)
        time.sleep(0.5)
        self.assertEqual(self.zebra_output.printed, [])  # longer than the timeout would be, nothing sent
        control.resume()
        thread.join(10)
        self.assertEqual(results[0].status, "done")
        self.assertEqual(len(self.zebra_output.printed), 2)

    def test_zebra_aborted(self):
        control = Control()
        control.pause()
        thread, results = self.run_in_thread(self.zebra(), "zpl", b"^XA^FDa^FS^XZ", timeout=5, control=control)
        time.sleep(0.2)
        control.abort("display")
        thread.join(10)
        self.assertEqual((results[0].status, results[0].code, results[0].detail), ("failed", "aborted",
                                                                                   {"by": "display"}))
        self.assertEqual(self.zebra_output.printed, [])

    def test_zebra_pause_command_holds_the_printer(self):
        printer = simulator.ZebraPrinter(simulator.PrinterState(), simulator.Output(), render=None)
        self.addCleanup(printer.stopped.set)
        printer.control("~PP")
        self.assertEqual(zebra.parse(printer.status())["errors"], ["paused"])
        printer.add("^XA^XZ")
        printer.control("~JA")
        printer.control("~PS")
        self.assertEqual(zebra.parse(printer.status())["formats_in_buffer"], 0)

    def test_brother_aborted_before_the_next_label(self):
        from PIL import Image

        pins = drivers.ptouch_print_pins("E550W", 12)
        payload, pages = drivers.ptouch_job("E550W", 12, [Image.new("1", (40, pins), 1)] * 3)
        control = Control()
        control.pause()
        thread, results = self.run_in_thread(TcpDevice("127.0.0.1", self.brother_server.port), "ptouch", payload,
                                             pages=pages, expected_tape_mm=12, timeout=5, control=control)
        time.sleep(0.2)
        control.abort("server")
        thread.join(10)
        self.assertEqual((results[0].status, results[0].code), ("failed", "aborted"))
        self.assertEqual(self.brother_output.printed, [])

    def test_jobs_split_into_labels(self):
        from PIL import Image

        pins = drivers.ptouch_print_pins("E550W", 12)
        payload, _pages = drivers.ptouch_job("E550W", 12, [Image.new("1", (40, pins), 0)] * 3)
        parts = brother.split_pages(payload)
        self.assertEqual((len(parts), b"".join(parts)), (3, payload))
        self.assertEqual([part[-1] for part in parts], [0x0C, 0x0C, 0x1A])
        self.assertEqual(brother.split_pages(b"x"), [b"x"])  # not raster data: in one piece
        self.assertEqual(zebra.split_pages(b"^XA^FDa^XZ\n^XA^FDb^XZ"), [b"^XA^FDa^XZ", b"\n^XA^FDb^XZ"])
        self.assertEqual(zebra.split_pages(b"~HS"), [b"~HS"])
