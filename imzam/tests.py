import os
import socket
from unittest import TestCase
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.db import OperationalError
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.test import TestCase as DjangoTestCase

from .client_ip import client_ip
from .settings import parse_bool
from .local_network import LocalNetworkMiddleware


class EnvironmentBooleanTests(TestCase):
    def test_true_values(self):
        for value in ("y", "yes", "t", "true", "on", "1", "TRUE", "Yes"):
            with self.subTest(value=value):
                self.assertIs(parse_bool(value), True)

    def test_false_values(self):
        for value in ("n", "no", "f", "false", "off", "0", "FALSE", "Off"):
            with self.subTest(value=value):
                self.assertIs(parse_bool(value), False)

    def test_invalid_values_are_rejected(self):
        for value in ("", "invalid", "2", " true "):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_bool(value)


@override_settings(TRUSTED_PROXIES=["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12"])
class ClientAddressTests(SimpleTestCase):
    """Behind HAProxy (10.x) and nginx (172.x): the client is the first address from the right that is not a
    trusted proxy's; what the client wrote into X-Forwarded-For itself is never believed."""

    def address(self, forwarded=None, remote="172.18.0.5"):
        headers = {"HTTP_X_FORWARDED_FOR": forwarded} if forwarded is not None else {}
        return client_ip(RequestFactory().get("/", REMOTE_ADDR=remote, **headers))

    def test_the_address_the_trusted_proxy_appended(self):
        self.assertEqual(self.address("203.0.113.7, 10.0.0.2"), "203.0.113.7")

    def test_what_the_client_sent_itself_is_ignored(self):
        self.assertEqual(self.address("192.0.2.1, 203.0.113.7, 10.0.0.2"), "203.0.113.7")
        self.assertEqual(self.address("192.0.2.1,198.51.100.9 , 203.0.113.7,10.0.0.2"), "203.0.113.7")

    def test_without_proxies(self):
        self.assertEqual(self.address(remote="203.0.113.7"), "203.0.113.7")
        self.assertEqual(self.address("192.0.2.1", remote="203.0.113.7"), "203.0.113.7")  # no proxy appended that

    def test_only_trusted_addresses(self):
        self.assertEqual(self.address(remote="127.0.0.1"), "127.0.0.1")  # development
        self.assertEqual(self.address("10.0.0.9, 10.0.0.2"), "10.0.0.9")

    def test_garbage_in_the_chain(self):
        self.assertIsNone(self.address("203.0.113.7, unknown, 10.0.0.2"))
        self.assertEqual(self.address("garbage, 203.0.113.7, 10.0.0.2"), "203.0.113.7")  # left of the client

    def test_ipv6(self):
        self.assertEqual(self.address("2001:db8::7, 10.0.0.2"), "2001:db8::7")

    @override_settings(LOCAL_NETWORK_SOURCES=["192.0.2.1"])
    def test_a_forged_header_does_not_make_a_local_member(self):
        middleware = LocalNetworkMiddleware(lambda request: HttpResponse())
        request = RequestFactory().get("/", REMOTE_ADDR="172.18.0.5",
                                       HTTP_X_FORWARDED_FOR="192.0.2.1, 203.0.113.7, 10.0.0.2")
        request.user, request.session = AnonymousUser(), {}
        middleware(request)
        self.assertFalse(request.from_local_network)
        request = RequestFactory().get("/", REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR="192.0.2.1, 10.0.0.2")
        request.user, request.session = AnonymousUser(), {}
        middleware(request)
        self.assertTrue(request.from_local_network)


@override_settings(LOCAL_NETWORK_SOURCES=["das.zam.haus"], LOCAL_NETWORK_DNS_CACHE_SECONDS=60)
class LocalNetworkDNSTests(SimpleTestCase):
    def setUp(self):
        self.middleware = LocalNetworkMiddleware(lambda request: HttpResponse())

    def visit(self, address):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = {}
        with patch("imzam.local_network.client_ip", return_value=address):
            self.assertEqual(self.middleware(request).status_code, 200)
        return request.session.get("is_local_visit", False)

    @override_settings(LOCAL_NETWORK_SOURCES=["das.zam.haus", "other.example.org"])
    def test_all_a_records_from_all_hostnames_match(self):
        with patch("imzam.local_network.socket.gethostbyname_ex", side_effect=[
            ("das.zam.haus", [], ["192.0.2.1", "192.0.2.2"]),
            ("other.example.org", [], ["198.51.100.3"]),
        ]) as resolve:
            for address in ("192.0.2.1", "192.0.2.2", "198.51.100.3"):
                self.assertTrue(self.visit(address))
            self.assertFalse(self.visit("203.0.113.4"))
            self.assertFalse(self.visit("2001:db8::1"))
        self.assertEqual([call.args for call in resolve.call_args_list], [("das.zam.haus",), ("other.example.org",)])

    @override_settings(LOCAL_NETWORK_SOURCES=["192.0.2.5", "198.51.100.0/24", "2001:db8::1", "2001:db8:1::/48"])
    def test_ipv4_and_ipv6_addresses_and_ranges_need_no_dns(self):
        with patch("imzam.local_network.socket.gethostbyname_ex") as resolve:
            for address in ("192.0.2.5", "198.51.100.0", "198.51.100.255", "2001:db8::1", "2001:db8:1::42"):
                self.assertTrue(self.visit(address), address)
            for address in ("192.0.2.6", "198.51.101.1", "2001:db8::2", "2001:db8:2::1", None, "invalid"):
                self.assertFalse(self.visit(address), address)
        resolve.assert_not_called()

    @override_settings(LOCAL_NETWORK_SOURCES=[])
    def test_empty_configuration_disables_network_grants(self):
        with patch("imzam.local_network.socket.gethostbyname_ex") as resolve:
            self.assertFalse(self.visit("192.0.2.1"))
        resolve.assert_not_called()

    def test_dns_results_refresh_after_cache_expiry(self):
        with patch("imzam.local_network.monotonic", return_value=100) as now, patch(
            "imzam.local_network.socket.gethostbyname_ex",
            side_effect=[("das.zam.haus", [], ["192.0.2.1"]), ("das.zam.haus", [], ["192.0.2.2"])],
        ) as resolve:
            self.assertTrue(self.visit("192.0.2.1"))
            now.return_value = 159
            self.assertTrue(self.visit("192.0.2.1"))
            self.assertEqual(resolve.call_count, 1)
            now.return_value = 160
            self.assertTrue(self.visit("192.0.2.2"))
            self.assertFalse(self.visit("192.0.2.1"))
            self.assertEqual(resolve.call_count, 2)

    @override_settings(LOCAL_NETWORK_SOURCES=["das.zam.haus", "192.0.2.9"])
    def test_failed_refresh_discards_old_dns_results_but_keeps_literal_sources(self):
        with patch("imzam.local_network.monotonic", return_value=100) as now, patch(
            "imzam.local_network.socket.gethostbyname_ex",
            side_effect=[("das.zam.haus", [], ["192.0.2.1"]), socket.gaierror("unavailable")],
        ) as resolve:
            self.assertTrue(self.visit("192.0.2.1"))
            now.return_value = 160
            with self.assertLogs("imzam.local_network", level="WARNING"):
                self.assertFalse(self.visit("192.0.2.1"))
            self.assertTrue(self.visit("192.0.2.9"))
            self.assertEqual(resolve.call_count, 2)

    @override_settings(LOCAL_NETWORK_DNS_CACHE_SECONDS=0)
    def test_cache_can_be_disabled(self):
        with patch("imzam.local_network.socket.gethostbyname_ex", return_value=("das.zam.haus", [], ["192.0.2.1"])) as resolve:
            self.assertTrue(self.visit("192.0.2.1"))
            self.assertTrue(self.visit("192.0.2.1"))
            self.assertEqual(resolve.call_count, 2)


@override_settings(ALLOWED_HOSTS=["inventar.zam.haus"], CANONICAL_HOST_REDIRECT=True,
                   DEFAULT_URL="https://inventar.zam.haus")
class HealthCheckTests(DjangoTestCase):
    def test_ok_for_any_host_without_redirect(self):
        for host in ("inventar.zam.haus", "10.0.0.5", "unknown.example"):
            with self.subTest(host=host):
                response = self.client.get("/healthz", HTTP_HOST=host)
                self.assertEqual((response.status_code, response.content), (200, b"ok\n"))

    def test_database_unavailable(self):
        with patch("imzam.health.connection.cursor", side_effect=OperationalError("down")):
            response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)

    def test_other_paths_are_still_redirected(self):
        self.assertEqual(self.client.get("/", HTTP_HOST="unknown.example").status_code, 301)


class EnvironmentTests(SimpleTestCase):
    """Every setting reads the environment the same way (imzam/settings.py: env_bool, env_int, env_json, env_list)."""

    def test_flags_numbers_and_lists(self):
        from django.core.exceptions import ImproperlyConfigured
        from . import settings as configured
        with patch.dict(os.environ, {"FLAG": "false", "EMPTY": " ", "NUMBER": "12", "LIST": " a, ,b ",
                                          "NONE": "", "OLD_NUMBER": "7"}, clear=False):
            self.assertIs(configured.env_bool("FLAG", True), False)  # IGNORE_LOCAL_SETTINGS=false meant true before
            self.assertIs(configured.env_bool("EMPTY", True), True)
            self.assertIs(configured.env_bool("UNSET_FLAG", None), None)
            self.assertEqual(configured.env_int("NUMBER", 1), 12)
            self.assertEqual(configured.env_int("UNSET_NUMBER", 3, former=["OLD_NUMBER"]), 7)
            self.assertEqual(configured.env_json("UNSET_JSON", [1]), [1])
            self.assertEqual(configured.env_list("LIST", "x"), ["a", "b"])
            self.assertEqual(configured.env_list("NONE", "x"), [])  # set but empty: none
            self.assertEqual(configured.env_list("UNSET_LIST", "x,y"), ["x", "y"])
            with self.assertRaisesMessage(ImproperlyConfigured, "FLAG='false' is not a whole number"):
                configured.env_int("FLAG", 1)
            with self.assertRaisesMessage(ImproperlyConfigured, "NUMBER='12' is not true or false"):
                configured.env_bool("NUMBER", False)


class SystemCheckTests(SimpleTestCase):
    def ids(self, check):
        return [message.id for message in check(None)]

    @override_settings(DEBUG=False, SECRET_KEY="short")
    def test_secret_key(self):
        from .checks import secret_key
        self.assertEqual(self.ids(secret_key), ["imzam.W002"])
        with override_settings(SECRET_KEY="x" * 48):
            self.assertEqual(self.ids(secret_key), [])

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["inventar.zam.haus", ".example.org"],
                       DEFAULT_URL="https://inventar.zam.haus", LABEL_ID_RESOLVER_URL="https://id.zam.haus/",
                       LABEL_ID_RESOLVER_HOSTS=["i.zam.haus", "id.zam.haus", "i.localhost", "id.example.org"])
    def test_hosts_that_are_served_must_be_allowed(self):
        from .checks import hosts_served
        messages = hosts_served(None)
        self.assertEqual({message.id for message in messages}, {"imzam.W001"})
        self.assertEqual(sorted(message.msg.split(" ")[0] for message in messages),
                         ["i.zam.haus", "id.zam.haus", "id.zam.haus"])  # resolver URL and host; not *.localhost
        with override_settings(ALLOWED_HOSTS=["*"]):
            self.assertEqual(hosts_served(None), [])

    @override_settings(TRUSTED_PROXIES=["10.0.0.0/8", "nginx"], MAPS_ENABLED=True, MAPS_START=[49.5, 11])
    def test_addresses_read_on_every_request(self):
        from .checks import addresses
        self.assertEqual(self.ids(addresses), ["imzam.E002", "imzam.E003"])
