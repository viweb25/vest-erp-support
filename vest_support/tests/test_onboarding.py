from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from vest_support import onboarding
from vest_support.provisioning import fiscal_year

class TestOnboarding(IntegrationTestCase):
	def test_financial_year_follows_the_country(self):
		self.assertEqual(fiscal_year("India", date(2026, 12, 7)), ("2026-04-01", "2027-03-31"))
		self.assertEqual(fiscal_year("India", date(2026, 3, 31)), ("2025-04-01", "2026-03-31"))
		self.assertEqual(fiscal_year("Germany", date(2026, 12, 7)), ("2026-01-01", "2026-12-31"))
		# A year ends the day before the next one starts, so it also ends on a leap day.
		self.assertEqual(fiscal_year("South Africa", date(2027, 6, 1)), ("2027-03-01", "2028-02-29"))

	def test_sign_up_needs_outgoing_email(self):
		outgoing = "frappe.email.doctype.email_account.email_account.EmailAccount.find_default_outgoing"
		with (
			patch.dict(frappe.conf, {"vest_support_same_bench": 1, "vest_workspace_domain": "workspaces.example.com"}),
			patch.object(onboarding, "signup_plan", return_value="Trial"),
			patch(outgoing) as find_default_outgoing,
		):
			find_default_outgoing.return_value = None
			self.assertFalse(onboarding.signup_available())
			find_default_outgoing.return_value = object()
			self.assertTrue(onboarding.signup_available())
