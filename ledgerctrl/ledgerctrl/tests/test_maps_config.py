"""The Google Maps key comes from site config, not the code."""

import os
import re
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ledgerctrl.ledgerctrl.api.maps_api import get_google_maps_config

KEY_PATTERN = re.compile(r"AIza[0-9A-Za-z_-]{35}")


class TestMapsConfig(IntegrationTestCase):
    def tearDown(self):
        frappe.set_user("Administrator")
        super().tearDown()

    def test_key_comes_from_site_config(self):
        frappe.set_user("Administrator")
        with patch.dict(frappe.conf, {"google_maps_api_key": "test-maps-key"}):
            self.assertEqual(get_google_maps_config(), {"api_key": "test-maps-key"})
        with patch.dict(frappe.conf, {"google_maps_api_key": ""}):
            self.assertEqual(get_google_maps_config(), {"api_key": None})

    def test_guests_get_no_key(self):
        frappe.set_user("Guest")
        with patch.dict(frappe.conf, {"google_maps_api_key": "test-maps-key"}):
            self.assertEqual(get_google_maps_config(), {"api_key": None})

    def test_no_maps_key_in_the_app(self):
        hooks = frappe.get_hooks("app_include_js", app_name="ledgerctrl")
        self.assertFalse([h for h in hooks if "maps.googleapis.com" in h])
        root = os.path.dirname(frappe.get_app_path("ledgerctrl"))
        found = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("node_modules", ".git", "__pycache__")]
            for f in filenames:
                if f.endswith((".py", ".js", ".jsx", ".json", ".md", ".html", ".txt")):
                    path = os.path.join(dirpath, f)
                    with open(path, encoding="utf-8", errors="ignore") as fh:
                        if KEY_PATTERN.search(fh.read()):
                            found.append(os.path.relpath(path, root))
        self.assertEqual(found, [], "a Google API key is in the code")
