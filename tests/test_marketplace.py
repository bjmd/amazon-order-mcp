"""Configuration and authentication routing tests; no Amazon requests are made."""

import os
import asyncio
from urllib.parse import parse_qs, urlparse
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from amazonorders.conf import AmazonOrdersConfig
from amazonorders.session import AmazonSession

import amazon_order_mcp as server


class MarketplaceTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "AMAZON_USERNAME": "test@example.com",
            "AMAZON_PASSWORD": "test-password",
        }, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        server._session = None
        server._orders_client = None
        server._session_domain = None
        server._pending_otp_request = False

    def test_default_domain_is_com(self):
        self.assertEqual(server.get_amazon_domain(), "amazon.com")

    def test_normalizes_uk_hostname(self):
        os.environ["AMAZON_DOMAIN"] = " WWW.AMAZON.CO.UK "
        self.assertEqual(server.get_amazon_domain(), "amazon.co.uk")

    def test_invalid_domains_fail_before_login(self):
        with patch.object(server, "AmazonSession") as session:
            for domain in ("", "https://amazon.co.uk", "amazon.co.uk/orders", "example.com"):
                with self.subTest(domain=domain):
                    os.environ["AMAZON_DOMAIN"] = domain
                    with self.assertRaisesRegex(ValueError, "AMAZON_DOMAIN"):
                        server.get_orders_client()
            session.assert_not_called()

    def test_default_and_uk_sessions_receive_domain(self):
        with patch.object(server, "AmazonSession") as session, patch.object(server, "AmazonOrders"):
            server.get_orders_client()
            self.assertEqual(session.call_args.kwargs["domain"], "amazon.com")
            os.environ["AMAZON_DOMAIN"] = "amazon.co.uk"
            server.get_orders_client()
            self.assertEqual(session.call_args.kwargs["domain"], "amazon.co.uk")
            self.assertEqual(session.return_value.login.call_count, 2)

    def test_same_marketplace_reuses_authenticated_client(self):
        os.environ["AMAZON_DOMAIN"] = "amazon.co.uk"
        with patch.object(server, "AmazonSession") as session, patch.object(server, "AmazonOrders"):
            first = server.get_orders_client()
            self.assertIs(server.get_orders_client(), first)
            session.assert_called_once()
            session.return_value.login.assert_called_once()

    def test_real_library_builds_uk_login_and_order_urls(self):
        os.environ["AMAZON_DOMAIN"] = "amazon.co.uk"
        with TemporaryDirectory() as folder:
            config = AmazonOrdersConfig(
                config_path=os.path.join(folder, "config.yml"),
                data={"cookie_jar_path": os.path.join(folder, "cookies.json")},
            )

            def create_session(*args, **kwargs):
                return AmazonSession(*args, config=config, **kwargs)

            with patch.object(server, "AmazonSession", side_effect=create_session), \
                    patch.object(AmazonSession, "login"), \
                    patch("requests.Session.request") as request:
                server.get_orders_client()
                constants = server._session.config.constants
                self.assertEqual(constants.SIGN_IN_URL, "https://www.amazon.co.uk/ap/signin")
                self.assertEqual(constants.SIGN_IN_QUERY_PARAMS["openid.assoc_handle"], "gbflex")
                referer = urlparse(constants.BASE_HEADERS["Referer"])
                self.assertEqual(referer.netloc, "www.amazon.co.uk")
                self.assertEqual(parse_qs(referer.query)["openid.assoc_handle"], ["gbflex"])
                # UK configuration must not mutate defaults for other sessions.
                com = AmazonOrdersConfig(config_path=str(config.config_path) + ".com",
                                         data={"domain": "amazon.com"}).constants
                self.assertEqual(com.SIGN_IN_QUERY_PARAMS["openid.assoc_handle"], "usflex")
                self.assertTrue(constants.ORDER_HISTORY_URL.startswith("https://www.amazon.co.uk/"))
                self.assertTrue(constants.ORDER_DETAILS_URL.startswith("https://www.amazon.co.uk/"))
                self.assertEqual(constants.CURRENCY_SYMBOL, "£")
                request.assert_not_called()

    def test_failed_uk_login_cannot_return_previous_client(self):
        with patch.object(server, "AmazonSession") as session, patch.object(server, "AmazonOrders"):
            server.get_orders_client()
            os.environ["AMAZON_DOMAIN"] = "amazon.co.uk"
            session.return_value.login.side_effect = RuntimeError("Login failed")
            with self.assertRaisesRegex(RuntimeError, "Login failed"):
                server.get_orders_client()
            self.assertIsNone(server._orders_client)
            self.assertIsNone(server._session_domain)

    def test_marketplace_errors_are_configuration_errors(self):
        os.environ["AMAZON_DOMAIN"] = "example.com"
        result = asyncio.run(server.amazon_get_order_history())
        self.assertTrue(result.startswith("CONFIG_ERROR:"))


if __name__ == "__main__":
    unittest.main()
