from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from company_erp import branding
from vest_support import support


class TestSupport(IntegrationTestCase):
	def test_users_per_client_and_who_was_active_last(self):
		day = getdate("2026-12-07")
		rows = [
			frappe._dict(name="a", client="Acme", last_active="2026-12-07 09:00:00", last_login="2026-12-01"),
			frappe._dict(name="b", client="Acme", last_active=None, last_login="2026-12-07 11:00:00"),
			frappe._dict(name="c", client="Acme", last_active="2026-12-05 08:00:00", last_login=None),
			frappe._dict(name="d", client="Bright", last_active=None, last_login=None),
		]
		counts, recent = support._people(rows, day)
		self.assertEqual((counts["Acme"]["total"], counts["Acme"]["today"]), (3, 2))
		self.assertEqual((counts["Bright"]["total"], counts["Bright"]["today"]), (1, 0))
		self.assertEqual([row.name for row in recent], ["b", "a", "c"])  # never signed in: not listed

	def test_dashboard(self):
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			data = support.get_dashboard()
		self.assertEqual(
			[kpi["key"] for kpi in data["kpis"]], ["clients", "revenue", "trials", "payments", "people"]
		)
		self.assertIn("recent_people", data)
		for client in data["clients"]:
			self.assertEqual(set(client) & {"people", "active_today"}, {"people", "active_today"})

	def test_control_navigation_is_available_to_support_staff(self):
		bootinfo = frappe._dict(app_data=[{"app_name": "frappe"}, {"app_name": "erpnext"}])
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			branding.extend_bootinfo(bootinfo)
		self.assertEqual(bootinfo.app_data[0]["app_title"], "Vest Support")
		self.assertTrue(bootinfo.app_data[1]["vest_hidden"])
		self.assertEqual(bootinfo.vest_control_navigation["name"], "vest-support")
