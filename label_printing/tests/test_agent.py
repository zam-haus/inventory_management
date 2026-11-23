import base64
import json
import os
import re
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import LiveServerTestCase, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .. import services
from ..agent import Connection, Link, Printers, Refused, network_device, servers_of
from ..api import printer_name
from ..devices import usb
from ..models import PrintAgent, Printer
from .helpers import SETTINGS, SimulatedPrinters, labels

BROTHER_INFO = {"language": "ptouch", "model": "P900W", "manufacturer": "Brother", "product": "PT-P900W",
                "serial": "A1B2C3", "usb_id": "04f9:2085", "dpi": 360}


def create_agent(name="pi-lager", active=True):
    agent = PrintAgent(name=name, is_active=active)
    token = agent.new_token()
    agent.last_seen = timezone.now()
    agent.save()
    return agent, token


def usb_zebra(agent, uid="usb-0a5f-00a0-ZEBRA1", slug="zebra-usb"):
    printer = Printer.objects.create(name="Zebra USB", slug=slug, uid=uid, language="zpl", transport="agent",
                                     agent=agent)
    medium = labels(printer, name="57 × 32", width_mm=57, height_mm=32)
    return printer, medium


def temporary_directory(test):
    directory = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, directory)
    return directory


@override_settings(**SETTINGS, PRINT_AGENT_MAX_PRINTERS=3)
class AgentAccessAndPrinterTests(TestCase):
    """Agents are created by an admin and use their token; the printers they report are created inactive."""

    def setUp(self):
        self.agent, self.token = create_agent()

    def post(self, name, data, token=None, **kwargs):
        headers = {"Authorization": f"Bearer {token or self.token}"}
        return self.client.post(reverse(name, kwargs=kwargs), json.dumps(data), content_type="application/json",
                                headers=headers)

    def poll(self, printers=None, token=None):
        return self.post("print_agent_poll", {"version": "6.0", "hostname": "pi-lager", "printers": printers or {},
                                              "busy": []}, token=token)

    def test_only_agents_created_in_the_admin_are_let_in(self):
        self.assertEqual(self.client.post("/print/api/agent/register", "{}", content_type="application/json")
                         .status_code, 404)  # nothing registers itself
        response = self.poll(token="wrong" * 10)
        self.assertEqual(response.status_code, 401)
        self.assertIn("create the agent in the admin", response.json()["error"])
        self.assertEqual(self.client.post(reverse("print_agent_poll"), "{}", content_type="application/json")
                         .status_code, 401)
        self.assertEqual((self.poll().json()["printers"], self.poll().json()["jobs"]), ({}, []))
        old = self.post("print_agent_poll", {"version": "5.3", "busy": []})
        self.assertEqual((old.status_code, old.json()["error"]), (426, "update the print agent (version 6 or later)"))
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.hostname, "pi-lager")
        PrintAgent.objects.filter(pk=self.agent.pk).update(is_active=False)
        response = self.poll({"usb-04f9-2085-A1B2C3": {"info": BROTHER_INFO}})
        self.assertEqual(response.status_code, 403)  # locked out, also from reporting printers
        self.assertFalse(Printer.objects.exists())

    def test_admin_shows_the_token_once_as_configuration_entry(self):
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        response = self.client.post(reverse("admin:label_printing_printagent_add"),
                                    {"name": "pi-werkstatt", "is_active": "on"}, follow=True)
        agent = PrintAgent.objects.get(name="pi-werkstatt")
        token = re.search(r'&quot;token&quot;: &quot;([^&]+)&quot;', response.content.decode()).group(1)
        self.assertContains(response, "&quot;url&quot;: &quot;http://testserver&quot;")
        self.assertEqual(PrintAgent.for_token(token), agent)
        response = self.client.post(reverse("admin:label_printing_printagent_changelist"),
                                    {"action": "new_token", "_selected_action": [agent.pk]}, follow=True)
        self.assertIsNone(PrintAgent.for_token(token))  # the old one stops working
        new = re.search(r'&quot;token&quot;: &quot;([^&]+)&quot;', response.content.decode()).group(1)
        self.assertEqual(PrintAgent.for_token(new), agent)

    def test_new_printers_are_created_inactive(self):
        status = {"language": "ptouch", "ok": True, "errors": [], "media_width_mm": 24, "tape_color": "gelb",
                  "text_color": "schwarz"}
        report = {"usb-04f9-2085-A1B2C3": {"device": "/dev/usb/lp0", "info": BROTHER_INFO, "status": status}}
        answer = self.poll(report).json()
        self.assertEqual(([entry["active"] for entry in answer["printers"].values()], answer["jobs"]), ([False], []))
        printer = Printer.objects.get(uid="usb-04f9-2085-A1B2C3")
        self.assertEqual((printer.name, printer.language, printer.model, printer.dpi, printer.is_active,
                          printer.transport, printer.agent), ("Brother PT-P900W", "ptouch", "P900W", 360, False,
                                                              "agent", self.agent))
        self.assertEqual(printer.slug, "usb-04f9-2085-a1b2c3")
        self.assertEqual(printer.status_text, "Ready. Loaded: 24 mm tape, schwarz on gelb.")
        self.assertEqual(printer.unavailable_code(), "inactive")

    def test_names_of_new_printers(self):
        zebra = {"language": "zpl", "manufacturer": "Zebra Technologies", "product": "ZTC GK420t"}
        self.poll({"usb-0a5f-0081-Z1": {"info": zebra}, "bt-a1b2c3d4e5f6": {
            "info": {"language": "ptouch", "manufacturer": "Brother", "product": "PT-P710BT6522"}},
            "usb-0a5f-0081-Z2": {"info": {"language": "zpl"}}})
        self.assertEqual(dict(Printer.objects.values_list("uid", "name")), {
            "usb-0a5f-0081-Z1": "Zebra GK420t", "bt-a1b2c3d4e5f6": "Brother PT-P710BT6522",
            "usb-0a5f-0081-Z2": "usb-0a5f-0081-Z2"})
        self.assertEqual(printer_name({"manufacturer": "Zebra", "product": "Zebra ZD421"}), "Zebra ZD421")

    def test_activated_printer_gets_jobs(self):
        self.poll({"usb-04f9-2085-A1B2C3": {"info": BROTHER_INFO}})
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        printer = Printer.objects.get()
        response = self.client.post(reverse("admin:label_printing_printer_changelist"),
                                    {"action": "activate", "_selected_action": [printer.pk]}, follow=True)
        self.assertContains(response, "Brother PT-P900W is active. It takes no label material on hand.")
        printer.refresh_from_db()
        medium = labels(printer, name="24 mm", ptouch_tape=24)
        job = services.submit(printer=printer, medium=medium, layout_key="test", subject_type="printer",
                              subjects=[printer])
        answer = self.poll().json()
        self.assertEqual(answer["printers"], {"usb-04f9-2085-A1B2C3": {
            "name": "Brother PT-P900W", "active": True, "language": "ptouch", "check_status": True,
            "offset_x": 0, "offset_y": 0, "tapes": []}})
        sent, = answer["jobs"]
        self.assertEqual((sent["id"], sent["printer"], sent["expected_tape_mm"]), (job.pk, "usb-04f9-2085-A1B2C3", 24))
        self.assertIsNone(sent["expected_length"])  # Zebra only: [height in mm, dpi]

    def test_unknown_brother_model_must_be_chosen_before_activating(self):
        self.poll({"usb-04f9-20c7-X": {"info": {**BROTHER_INFO, "model": ""}}})
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        response = self.client.post(reverse("admin:label_printing_printer_changelist"),
                                    {"action": "activate", "_selected_action": [Printer.objects.get().pk]}, follow=True)
        self.assertContains(response, "Choose one of E550W")
        self.assertFalse(Printer.objects.get().is_active)

    def test_a_printer_found_again_stays_as_it_was(self):
        printer, _medium = usb_zebra(self.agent)
        Printer.objects.filter(pk=printer.pk).update(is_active=True, name="Zebra Lager")
        self.poll()  # unplugged, or the agent restarted
        self.poll({printer.uid: {"info": {"language": "zpl", "model": "GK420t"}}})
        printer.refresh_from_db()
        self.assertEqual((printer.is_active, printer.name, printer.agent, Printer.objects.count()),
                         (True, "Zebra Lager", self.agent, 1))

    def test_printer_moves_to_another_agent_and_stays_active(self):
        old, _token = create_agent("old")
        printer, _medium = usb_zebra(old)
        Printer.objects.filter(pk=printer.pk).update(is_active=True)
        self.poll({printer.uid: {"info": {"language": "zpl"}}})
        printer.refresh_from_db()
        self.assertEqual((printer.agent, printer.is_active), (self.agent, True))
        inactive, _medium = usb_zebra(old, uid="usb-0a5f-00a0-ZEBRA2", slug="zebra-2")
        Printer.objects.filter(pk=inactive.pk).update(is_active=False)
        self.poll({inactive.uid: {"info": {"language": "zpl"}}})
        inactive.refresh_from_db()
        self.assertEqual((inactive.agent, inactive.is_active), (self.agent, False))

    def test_limits_and_junk(self):
        reports = {f"usb-0a5f-00a0-{n}": {"info": {"language": "zpl"}} for n in range(5)}
        reports["bad id!"] = {"info": {"language": "zpl"}}
        reports["usb-1234-5678-X"] = {"info": {"language": "escp"}}
        self.poll(reports)
        self.assertEqual(Printer.objects.count(), 3)


@override_settings(**SETTINGS)
class AgentApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.agent, cls.token = create_agent()
        cls.printer, cls.medium = usb_zebra(cls.agent)

    def post(self, name, data=None, token=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), json.dumps(data or {}), content_type="application/json",
                                headers={"Authorization": f"Bearer {token or self.token}"})

    def poll(self):
        return self.post("print_agent_poll", {"version": "6.0", "busy": []}).json()

    def queue(self):
        self.printer.refresh_from_db()
        return services.submit(printer=self.printer, medium=self.medium, layout_key="test", subject_type="printer",
                               subjects=[self.printer])

    def test_agent_goes_offline_or_inactive(self):
        PrintAgent.objects.filter(pk=self.agent.pk).update(last_seen=timezone.now() - timedelta(seconds=31))
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.unavailable_reason(), "The print agent of this printer is offline.")
        PrintAgent.objects.filter(pk=self.agent.pk).update(last_seen=timezone.now(), is_active=False)
        self.assertEqual(self.printer.unavailable_code(), "agent_offline")

    def test_job_round_trip(self):
        job = self.queue()
        answer, = self.poll()["jobs"]
        self.assertEqual((answer["printer"], base64.b64decode(answer["payload"])), (self.printer.uid, bytes(job.payload)))
        self.assertEqual(self.poll()["jobs"], [])  # claimed once
        result = {"status": "failed", "code": "head_open", "detail": {}, "printer_status": {"errors": ["head_open"]}}
        self.assertEqual(self.post("print_agent_result", result, pk=job.pk).json(), {"ok": True})
        job.refresh_from_db()
        self.assertEqual((job.status, job.message, job.agent), ("failed", "The print head is open.", self.agent))
        self.assertEqual(self.post("print_agent_result", result, pk=job.pk).status_code, 409)

    def test_only_the_claiming_agent_reports(self):
        job = self.queue()
        self.poll()
        _other, other_token = create_agent("other")
        self.assertEqual(self.post("print_agent_result", {"status": "done"}, token=other_token, pk=job.pk).status_code, 404)
        self.assertEqual(self.post("print_agent_result", {"status": "maybe"}, pk=job.pk).status_code, 400)


def network_zebra(agent, host="192.0.2.20", port=9100, slug="zebra-halle"):
    """A Zebra in a network the server cannot reach, set up in the admin for the agent that can."""
    printer = Printer.objects.create(name="Zebra Halle", slug=slug, language="zpl", transport="agent_network",
                                     host=host, port=port, agent=agent)
    medium = labels(printer, name="57 × 32", width_mm=57, height_mm=32)
    return printer, medium


@override_settings(**SETTINGS)
class NetworkPrinterViaAgentTests(TestCase):
    """Network printers the server cannot reach, set up in the admin with host, port and the agent that prints on
    them: the poll's answer names them for the agent, which reports them by their short name."""

    @classmethod
    def setUpTestData(cls):
        cls.agent, cls.token = create_agent()
        cls.printer, cls.medium = network_zebra(cls.agent)

    def poll(self, version="6.4", printers=None):
        return self.client.post(reverse("print_agent_poll"),
                                json.dumps({"version": version, "busy": [], "printers": printers or {}}),
                                content_type="application/json", headers={"Authorization": f"Bearer {self.token}"}
                                ).json()

    def test_needs_host_and_agent(self):
        printer = Printer(name="Zebra", slug="zebra", language="zpl", transport="agent_network")
        with self.assertRaises(ValidationError) as caught:
            printer.clean()
        self.assertEqual(set(caught.exception.message_dict), {"host", "agent"})
        self.assertEqual(caught.exception.message_dict["agent"], ["Choose the print agent that prints on the printer."])
        for host in ("192.0.2.20:9100", "tcp://zebra", "zebra halle", "zebra/1", "[fd00::20]", "fd00::20:9100x"):
            printer = Printer(name="Zebra", slug="zebra", language="zpl", transport="agent_network", host=host,
                              agent=self.agent)
            with self.assertRaises(ValidationError, msg=host) as caught:
                printer.clean()
            self.assertEqual(set(caught.exception.message_dict), {"host"})
        for host in (" zebra-halle.lan ", "192.0.2.20", "fd00::20"):
            printer = Printer(name="Zebra", slug="zebra", language="zpl", transport="agent_network", host=host,
                              agent=self.agent)
            printer.clean()
            self.assertEqual(printer.host, host.strip())

    def test_poll_names_it_with_host_and_port(self):
        Printer.objects.create(name="Brother Halle", slug="ptouch-halle", language="ptouch", model="P900W", dpi=360,
                               transport="agent_network", host="fd00::21", port=9101, agent=self.agent)
        # once on the agent, now reached by the server itself: not the agent's any more
        Printer.objects.create(name="Zebra Büro", slug="zebra-buero", language="zpl", transport="network",
                               host="192.0.2.30", agent=self.agent)
        printers = self.poll()["printers"]
        self.assertEqual(set(printers), {"zebra-halle", "ptouch-halle"})
        self.assertEqual(printers["zebra-halle"]["network"], {"host": "192.0.2.20", "port": 9100, "model": ""})
        self.assertEqual(printers["ptouch-halle"]["network"],
                         {"host": "fd00::21", "port": 9101, "model": "P900W", "dpi": 360})

    def test_reported_by_short_name(self):
        status = {"ok": True, "errors": [], "label_length_dots": 256, "thermal_transfer": True}
        self.poll(printers={"zebra-halle": {"device": "tcp://192.0.2.20:9100", "status": status,
                                            "info": {"language": "zpl", "model": "GK420t", "dpi": 203}}})
        self.assertEqual(Printer.objects.count(), 1)  # the printer from the admin, not a new one
        self.printer.refresh_from_db()
        self.assertEqual((self.printer.uid, self.printer.transport, self.printer.info["model"],
                          self.printer.last_status["label_length_mm"]), (None, "agent_network", "GK420t", 32))
        # another agent cannot claim it by its short name
        _other, other_token = create_agent("other")
        self.client.post(reverse("print_agent_poll"), json.dumps({"version": "6.4", "busy": [], "printers": {
            "zebra-halle": {"info": {"language": "zpl"}}}}), content_type="application/json",
            headers={"Authorization": f"Bearer {other_token}"})
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.agent, self.agent)
        self.assertEqual(Printer.objects.get(uid="zebra-halle").transport, "agent")  # a printer of its own

    def test_jobs_only_for_agents_that_print_on_network_printers(self):
        self.poll(version="6.3")
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.unavailable_code(), "agent_outdated")
        self.assertIn("update it (version 6.4 or later)", str(self.printer.unavailable_reason()))
        with self.assertRaisesMessage(services.PrintError, "too old for network printers"):
            services.submit(printer=self.printer, medium=self.medium, layout_key="test", subject_type="printer",
                            subjects=[self.printer])
        self.assertEqual(self.poll(version="6.4")["jobs"], [])
        self.assertEqual(self.printer.unavailable_code(), "")
        PrintAgent.objects.filter(pk=self.agent.pk).update(last_seen=timezone.now() - timedelta(seconds=31))
        self.assertEqual(self.printer.unavailable_code(), "agent_offline")
        self.poll()
        job = services.submit(printer=self.printer, medium=self.medium, layout_key="test", subject_type="printer",
                              subjects=[self.printer])
        answer, = self.poll()["jobs"]
        self.assertEqual((answer["id"], answer["printer"], answer["language"]), (job.pk, "zebra-halle", "zpl"))


class NetworkDeviceTests(SimpleTestCase):
    def test_addresses_of_network_printers_named_by_the_server(self):
        self.assertEqual(network_device("192.0.2.20", 9100), "tcp://192.0.2.20:9100")
        self.assertEqual(network_device("zebra.lan", 9101), "tcp://zebra.lan:9101")
        self.assertEqual(network_device("fd00::20", 9100), "tcp://[fd00::20]:9100")
        for host, port in (("", 9100), (None, 9100), ("a b", 9100), ("a/b", 9100), ("[::1]", 9100), ("zebra", 0),
                           ("zebra", 70000), ("zebra", "9100"), ("zebra", True)):
            with self.assertRaises(ValueError, msg=(host, port)):
                network_device(host, port)

    def test_printers_named_by_the_server_join_and_leave(self):
        printers = Printers([{"uid": "static", "device": "tcp://192.0.2.1:9100", "language": "zpl"}], find=lambda: [])
        printers.use_network({"zebra-halle": {"language": "zpl", "network": {"host": "192.0.2.20", "port": 9100,
                                                                              "model": ""}},
                              "ptouch-halle": {"language": "ptouch", "network": {"host": "192.0.2.21", "port": 9100,
                                                                                  "model": "P900W", "dpi": 360}},
                              "broken": {"language": "zpl", "network": {"host": "a b", "port": 9100}},
                              "usb-0a5f-00a0-Z1": {"language": "zpl"}})
        # printable at once, found with the next scan
        self.assertEqual(printers.get("zebra-halle")["device"], "tcp://192.0.2.20:9100")
        printers.identify = lambda printer: {}  # no Zebra there to ask
        printers.scan()
        self.assertEqual(set(printers.report()), {"static", "zebra-halle", "ptouch-halle"})
        self.assertEqual(printers.report()["ptouch-halle"]["info"],
                         {"language": "ptouch", "model": "P900W", "dpi": 360})
        printers.use_network({})
        printers.scan()
        self.assertEqual((set(printers.report()), printers.get("zebra-halle")), ({"static"}, None))


class UsbDiscoveryTests(SimpleTestCase):
    def fake_sysfs(self, devices):
        root = temporary_directory(self)
        for index, (vendor, product, serial) in enumerate(devices):
            usb_dir = os.path.join(root, "devices", f"1-1.{index + 2}")
            interface = os.path.join(usb_dir, f"1-1.{index + 2}:1.0")
            os.makedirs(interface)
            for name, value in (("idVendor", vendor), ("idProduct", product), ("serial", serial),
                                ("manufacturer", "Maker"), ("product", f"Printer {index}")):
                if value is not None:
                    with open(os.path.join(usb_dir, name), "w") as file:
                        file.write(value + "\n")
            os.makedirs(os.path.join(root, "class", f"lp{index}"))
            os.symlink(interface, os.path.join(root, "class", f"lp{index}", "device"))
        return os.path.join(root, "class")

    def test_brother_and_zebra_with_stable_ids(self):
        sysfs = self.fake_sysfs([("04f9", "2085", "A1B2C3"), ("0a5f", "00a0", None), ("03f0", "1234", "HP"),
                                 ("04f9", "2061", "P7SERIAL")])
        found = usb.find_printers(sysfs, "/dev/usb")
        self.assertEqual([(p["uid"], p["device"], p["language"], p["model"], p.get("dpi")) for p in found], [
            ("usb-04f9-2085-A1B2C3", "/dev/usb/lp0", "ptouch", "P900W", 360),
            ("usb-0a5f-00a0-1-1.3", "/dev/usb/lp1", "zpl", "", None),  # no serial number: the USB port
            ("usb-04f9-2061-P7SERIAL", "/dev/usb/lp3", "ptouch", "P700", 180),
        ])


class AgentConfigurationTests(SimpleTestCase):
    def test_servers_with_their_tokens(self):
        config = {"servers": [{"url": "https://a/", "token": "t1"}]}
        self.assertEqual(servers_of(config, ["http://b:8000", "https://a"], ["t2", "t3"]),
                         [{"url": "https://a", "token": "t3"}, {"url": "http://b:8000", "token": "t2"}])
        for bad in ({"servers": ["https://a"]}, {"servers": [{"url": "https://a"}]}):
            with self.assertRaises(ValueError):
                servers_of(bad)
        with self.assertRaises(ValueError):
            servers_of({"servers": []}, ["https://a"], [])


@override_settings(**SETTINGS)
class AgentTests(SimulatedPrinters, LiveServerTestCase):
    """The agent, created in the admin, works with the live test server and prints on fake printers reached via
    tcp://."""

    def setUp(self):
        super().setUp()
        self.printers = Printers([
            {"uid": "zebra-lan", "device": f"tcp://127.0.0.1:{self.zebra_server.port}", "language": "zpl"},
            {"uid": "ptouch-lan", "device": f"tcp://127.0.0.1:{self.brother_server.port}", "language": "ptouch",
             "model": "E550W"},
        ], find=lambda: [])
        self.agent, token = create_agent("pi-lager")
        self.link = Link({"url": self.live_server_url, "token": token}, self.printers,
                         {"poll_interval": 0, "report_interval": 60}, "pi-test")

    def activate(self, uid):
        Printer.objects.filter(uid=uid).update(is_active=True)
        printer = Printer.objects.get(uid=uid)
        return printer, labels(printer, name="57 × 32", width_mm=57, height_mm=32)

    def test_report_activate_print(self):
        self.brother_state.tape_color = 0x06  # yellow tape
        self.printers.scan()
        self.printers.check()
        self.assertFalse(self.link.poll_once())  # reports both printers
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.hostname, "pi-test")
        zebra = Printer.objects.get(uid="zebra-lan")
        self.assertEqual((zebra.is_active, zebra.dpi, zebra.info["model"]), (False, 203, "GK420t"))
        self.assertEqual(Printer.objects.get(uid="ptouch-lan").last_status["tape_color"], "gelb")

        zebra, medium = self.activate("zebra-lan")
        job = services.submit(printer=zebra, medium=medium, layout_key="test", subject_type="printer",
                              subjects=[zebra], copies=2)
        self.assertTrue(self.link.poll_once())
        self.printers.wait_idle()  # each printer prints in a thread of its own
        job.refresh_from_db()
        self.assertEqual((job.status, job.claimed_by), ("done", "pi-lager"))  # the agent's name in the admin
        self.assertEqual(len(self.zebra_output.printed), 1)

    def test_network_printer_from_the_admin(self):
        """A printer set up in the admin as a network printer via this agent: named in the poll's answer, printed
        on, checked and reported by its short name."""
        printer = Printer.objects.create(name="Zebra Halle", slug="zebra-halle", language="zpl",
                                         transport="agent_network", host="127.0.0.1", port=self.zebra_server.port,
                                         agent=self.agent)
        medium = labels(printer, name="57 × 32", width_mm=57, height_mm=32)
        self.link.poll_once()  # the server learns the agent's version; the agent learns the printer
        job = services.submit(printer=printer, medium=medium, layout_key="test", subject_type="printer",
                              subjects=[printer])
        self.assertTrue(self.link.poll_once())  # printed before any scan found it
        self.printers.wait_idle()
        job.refresh_from_db()
        self.assertEqual((job.status, job.claimed_by), ("done", "pi-lager"))
        self.assertEqual(len(self.zebra_output.printed), 1)

        self.printers.static.clear()
        self.printers.scan()
        self.printers.check()
        self.link.poll_once()
        printer.refresh_from_db()
        self.assertEqual((printer.info["model"], printer.last_status["ok"]), ("GK420t", True))
        self.assertEqual(Printer.objects.filter(transport="agent_network").count(), 1)
        self.assertEqual(Printer.objects.count(), 1)  # the static ones were never reported

        # moved to the server (or deleted): the agent lets it go; switching servers forgets it too
        Printer.objects.filter(pk=printer.pk).update(transport="network")
        self.link.poll_once()
        self.printers.scan()
        self.assertNotIn("zebra-halle", self.printers.report())
        Printer.objects.filter(pk=printer.pk).update(transport="agent_network")
        self.link.poll_once()
        connection = Connection([{"url": self.live_server_url, "token": "a"}, {"url": "http://192.0.2.9", "token": "b"}],
                                self.printers, {}, "pi-test", link=lambda *args: type("Idle", (), {
                                    "start": lambda link: None, "stop": lambda link: None})())
        connection.link = self.link
        self.assertTrue(connection.switch(1))
        self.assertIsNone(self.printers.get("zebra-halle"))

    def test_deactivated_or_deleted_agent_is_refused(self):
        self.link.poll_once()
        PrintAgent.objects.update(is_active=False)
        with self.assertRaisesMessage(Refused, "deactivated in the admin"):
            self.link.poll_once()
        PrintAgent.objects.all().delete()
        with self.assertRaisesMessage(Refused, "unknown token"):
            self.link.poll_once()

    def test_printer_unplugged(self):
        self.printers.scan()
        self.link.poll_once()
        printer, medium = self.activate("zebra-lan")
        job = services.submit(printer=printer, medium=medium, layout_key="test", subject_type="printer",
                              subjects=[printer])
        self.printers.static.clear()
        self.printers.scan()
        self.link.poll_once()
        self.printers.wait_idle()
        job.refresh_from_db()
        self.assertEqual((job.status, job.code), ("failed", "unreachable"))
