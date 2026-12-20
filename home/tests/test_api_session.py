import responses as rsps
from django.test import SimpleTestCase

from home.integrations.session import ApiSession

URL = "https://api.example.com/things"


class ApiSessionTests(SimpleTestCase):
    @rsps.activate
    def test_default_timeout(self):
        rsps.add(
            rsps.GET, URL, match=[rsps.matchers.request_kwargs_matcher({"timeout": 10})]
        )
        self.assertTrue(ApiSession().get(URL).ok)

    @rsps.activate
    def test_timeout_can_be_overridden(self):
        rsps.add(
            rsps.POST, URL, match=[rsps.matchers.request_kwargs_matcher({"timeout": 3})]
        )
        self.assertTrue(ApiSession().post(URL, timeout=3).ok)

    @rsps.activate
    def test_retries_server_errors(self):
        rsps.add(rsps.GET, URL, status=503)
        rsps.add(rsps.GET, URL, json={"ok": True})
        self.assertEqual(ApiSession().get(URL).json(), {"ok": True})
