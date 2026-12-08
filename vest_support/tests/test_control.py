from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.exceptions import HTTPException

from company_erp import entitlement
from vest_support import control


class TestControl(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			control.sync_catalogue()

	def item(self, module, link_to, link_type="DocType"):
		name = control.item_key(module, link_type, link_to)
		self.assertTrue(frappe.db.exists("Vest Permission Item", name), name)
		return name

	def test_client_site_path_rejects_unsafe_or_unknown_sites(self):
		for site in ("../etc", "a/b", "", None, frappe.local.site, "no-such-site.example.com", "UPPER..x"):
			self.assertIsNone(control.client_site_config_path(site), site)

	def test_managed_only_on_control_site(self):
		with patch.dict(frappe.conf, {"vest_control_site": 0}):
			self.assertRaises(frappe.PermissionError, control.require_control_site)

	def test_catalogue_follows_the_menus(self):
		self.item("Stock", "Stock Entry")
		self.item("Stock", "Stock Balance", "Report")
		self.item("Payroll", "Salary Slip")
		self.item("FCRM", "CRM Lead")
		self.item("FCRM", "/crm/dashboard", "URL")
		self.item("Accounts", "Accounts", "Dashboard")
		self.item("Selling", "Selling", "Workspace")
		# ERPNext Setup is part of every site, never a checkbox
		self.assertFalse(frappe.db.exists("Vest Permission Item", {"module": "Setup"}))

	def test_tree_groups_apps_modules_sections(self):
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			tree = control.get_permission_tree()
		apps = {a["app"]: a for a in tree}
		self.assertEqual(set(apps), {"erpnext", "hrms", "crm", "frappe"})
		stock = next(m for m in apps["erpnext"]["modules"] if m["module"] == "Stock")
		labels = {s["label"] for s in stock["sections"]}
		self.assertIn("Reports", labels)
		self.assertEqual(apps["frappe"]["title"], "Vest Admin")
		self.assertTrue(apps["frappe"]["note"])
		self.assertIn("Users", {m["module"] for m in apps["frappe"]["modules"]})

	def test_entitlement_from_plan_and_ticks(self):
		accounts = frappe.get_all(
			"Vest Permission Item", filters={"module": "Accounts", "removed": 0}, pluck="name"
		)
		selling = frappe.get_all(
			"Vest Permission Item", filters={"module": "Selling", "removed": 0}, pluck="name"
		)
		sales_analytics = self.item("Selling", "Sales Analytics", "Report")
		stock_entry = self.item("Stock", "Stock Entry")
		leads = self.item("FCRM", "CRM Lead")

		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			plan = frappe.get_doc(
				{
					"doctype": "Vest Plan",
					"plan_name": "_Test Plan",
					"items": [{"item": i} for i in accounts + selling],
				}
			).insert()
			client = frappe.get_doc(
				{
					"doctype": "Vest Client",
					"client_name": "_Test Client",
					"site_name": "test-client.example.com",
					"plan": plan.name,
					"overrides": [
						{"item": stock_entry, "allow": 1},  # added
						{"item": leads, "allow": 1},  # added: switches the CRM app on
						{"item": sales_analytics, "allow": 0},  # removed from the plan
						{"item": accounts[0], "allow": 1},  # already in the plan: dropped
					],
					"payments": [{"payment_date": "2026-12-01", "amount": 100, "covers_until": "2026-12-31"}],
				}
			).insert()

		self.assertEqual(str(client.paid_until), "2026-12-31")
		self.assertEqual(client.sync_status, "Connector not configured")  # nothing written
		self.assertEqual(len(client.overrides), 3)

		result = control.build_entitlement(client)
		self.assertEqual(result["apps"], ["crm"])
		self.assertEqual(result["managed_apps"], ["crm", "hrms"])
		self.assertTrue({"Accounts", "Selling", "Stock", "FCRM"} <= set(result["modules"]))
		self.assertIn("Lead Syncing", result["managed_modules"])
		self.assertNotIn("Lead Syncing", result["modules"])
		self.assertNotIn("Payroll", result["modules"])
		self.assertIn("HR", result["managed_modules"])  # HR core goes with the HR app
		self.assertIn("Sales Analytics", result["denied"]["Report"])
		self.assertNotIn("Stock Entry", result["denied"]["DocType"])
		self.assertIn("Purchase Order", result["denied"]["DocType"])  # only in the Buying menu
		self.assertNotIn("Delivery Note", result["denied"]["DocType"])  # also in the Selling menu
		self.assertIn("Delivery Note", result["allowed_targets"]["DocType"])
		self.assertNotIn(self.item("Stock", "Delivery Note"), result["items"])

	def test_client_access_survives_install_without_validate(self):
		# Installing the app saves the empty single record without running validate.
		doc = frappe.get_doc("Vest Client Access")
		doc.run_method("on_update")

	def test_hr_leave_override_hides_desk_and_closes_employee_routes(self):
		items = frappe.get_all(
			"Vest Permission Item",
			filters={"app": "hrms", "module": ("in", ["Leaves", "Payroll"]), "removed": 0},
			fields=["name", "module"],
		)
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			plan = frappe.get_doc(
				{
					"doctype": "Vest Plan",
					"plan_name": "_Test HR Access Plan",
					"items": [{"item": row.name} for row in items],
				}
			).insert()
			client = SimpleNamespace(
				client_name="_Test HR Access",
				plan=plan.name,
				status="Active",
				paid_until=None,
				grace_days=0,
				overrides=[
					SimpleNamespace(item=row.name, allow=0) for row in items if row.module == "Leaves"
				],
			)
			access = control.build_entitlement(client)

		self.assertIn("hrms", access["products"])
		self.assertIn("Leaves", entitlement.blocked_modules(access))
		self.assertNotIn("Payroll", entitlement.blocked_modules(access))
		boot = frappe._dict(
			module_sidebars={
				"Leaves": {"module": "Leaves", "items": []},
				"Payroll": {"module": "Payroll", "items": []},
			},
		)
		with (
			patch.dict(frappe.session, {"user": "employee@example.com"}),
			patch.dict(frappe.conf, {"vest_entitlement": access}),
			patch.object(entitlement, "_sync_users_if_changed"),
			patch.object(frappe.local, "form_dict", frappe._dict(), create=True),
		):
			entitlement.extend_bootinfo(boot)
			self.assertEqual(set(boot.module_sidebars), {"Payroll"})
			self.assertFalse(entitlement.is_item_allowed("DocType", "Leave Application"))
			self.assertTrue(entitlement.is_item_allowed("DocType", "Salary Slip"))
			for path in (
				"/hrms/dashboard/leaves",
				"/hrms/leave-applications/new",
				"/api/method/hrms.api.get_leave_balance_map",
				"/api/resource/Leave Application",
			):
				with (
					patch.object(frappe.local, "request", SimpleNamespace(path=path), create=True),
					self.assertRaises(frappe.PermissionError),
				):
					entitlement.check_request()
			with patch.object(
				frappe.local, "request", SimpleNamespace(path="/hrms/dashboard/salary-slips"), create=True
			):
				entitlement.check_request()

	def test_crm_client_can_keep_deals_with_leads_disabled(self):
		leads = self.item("FCRM", "CRM Lead")
		deals = self.item("FCRM", "CRM Deal")
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			plan = frappe.get_doc(
				{
					"doctype": "Vest Plan",
					"plan_name": "_Test CRM Access Plan",
					"items": [{"item": leads}, {"item": deals}],
				}
			).insert()
			client = SimpleNamespace(
				client_name="_Test CRM Access",
				plan=plan.name,
				status="Active",
				paid_until=None,
				grace_days=0,
				overrides=[SimpleNamespace(item=leads, allow=0)],
			)
			access = control.build_entitlement(client)
			client.overrides = [SimpleNamespace(item=deals, allow=0)]
			leads_only = control.build_entitlement(client)
			client.overrides.append(SimpleNamespace(item=leads, allow=0))
			no_crm = control.build_entitlement(client)

		with (
			patch.dict(frappe.session, {"user": "sales@example.com"}),
			patch.dict(frappe.conf, {"vest_entitlement": access}),
			patch.object(entitlement, "_sync_users_if_changed"),
			patch.object(frappe.local, "request", SimpleNamespace(path="/crm", method="GET"), create=True),
			patch.object(frappe.local, "form_dict", frappe._dict(), create=True),
		):
			self.assertTrue(entitlement.is_app_allowed("crm"))
			with self.assertRaises(HTTPException) as redirect:
				entitlement.check_request()
			self.assertEqual(redirect.exception.response.location, "/crm/deals")
			frappe.local.request.path = "/crm/deals/view/list"
			entitlement.check_request()
			frappe.local.request.path = "/crm/leads/view/list"
			with self.assertRaises(frappe.PermissionError):
				entitlement.check_request()
			frappe.local.request.path = "/api/method/crm.api.doc.get_data"
			frappe.form_dict.doctype = "CRM Lead"
			with self.assertRaises(frappe.PermissionError):
				entitlement.check_request()
			with patch.dict(frappe.conf, {"vest_entitlement": leads_only}):
				self.assertTrue(entitlement.is_item_allowed("DocType", "CRM Lead"))
				deal = frappe.new_doc("CRM Deal")
				deal.flags.ignore_permissions = True
				with self.assertRaises(frappe.PermissionError):
					deal.run_method("before_insert")
			with patch.dict(frappe.conf, {"vest_entitlement": no_crm}):
				self.assertFalse(entitlement.is_app_allowed("crm"))
				frappe.local.request.path = "/crm/deals"
				with self.assertRaises(frappe.PermissionError):
					entitlement.check_request()

	def people_client(self, key):
		# Test data is rolled back once per class, so each test needs its own names.
		plan = frappe.get_doc({"doctype": "Vest Plan", "plan_name": f"_Test People Plan {key}"}).insert()
		return frappe.get_doc(
			{
				"doctype": "Vest Client",
				"client_name": f"_Test People Client {key}",
				"site_name": f"people-{key}.example.com",
				"plan": plan.name,
			}
		).insert()

	def test_access_is_per_client_not_per_person(self):
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			client = self.people_client("changes")
			frappe.get_doc(
				{"doctype": "Vest Client User", "client": client.name, "email": "ann@example.com"}
			).insert()
			result = control.build_entitlement(client)

		self.assertNotIn("people", result)  # everyone in the workspace gets the same access
		# Every module of the client apps is limited, also those no menu lists; Frappe's core is not.
		for module in ("Accounts", "Payroll", "FCRM", "HR", "Users"):
			self.assertIn(module, result["managed_modules"])
		self.assertNotIn("Setup", result["managed_modules"])
		self.assertNotIn("Core", result["managed_modules"])

	def test_people_follow_their_workspace(self):
		from vest_support import people

		def workspace(*emails):
			users = [
				frappe._dict(
					email=e,
					full_name=e.title(),
					enabled=1,
					last_login="2026-12-07 09:00:00",
					last_active="2026-12-07 09:30:00",
				)
				for e in emails
			]
			return patch.object(control, "read_workspace_users", return_value=users)

		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			client = self.people_client("sync")
			with workspace("ann@example.com", "bob@example.com"):
				self.assertTrue(people.sync_client(client.name))
			rows = frappe.get_all(
				"Vest Client User",
				filters={"client": client.name},
				fields=["email", "last_login", "last_active"],
				order_by="email",
			)
			self.assertEqual([r.email for r in rows], ["ann@example.com", "bob@example.com"])
			self.assertEqual(str(rows[0].last_active), "2026-12-07 09:30:00")
			self.assertEqual(str(rows[0].last_login), "2026-12-07 09:00:00")

			with workspace("ann@example.com"):  # Bob was deleted in the workspace
				people.sync_client(client.name)
			self.assertEqual(
				frappe.get_all("Vest Client User", filters={"client": client.name}, pluck="email"),
				["ann@example.com"],
			)

			with patch.object(control, "read_workspace_users", return_value=None):
				self.assertFalse(people.sync_client(client.name))  # unreadable: rows are kept
			self.assertTrue(frappe.db.exists("Vest Client User", {"client": client.name}))

	def test_workspace_times_come_in_vest_support_time(self):
		with patch.object(control, "get_system_timezone", return_value="Asia/Kolkata"):
			london = control.in_support_time("2026-12-07 10:00:00", "Europe/London")
			self.assertEqual(str(london), "2026-12-07 15:30:00")
			same = control.in_support_time("2026-12-07 10:00:00", "Asia/Kolkata")
			self.assertEqual(same, "2026-12-07 10:00:00")
			unknown = control.in_support_time("2026-12-07 10:00:00", "No/Such_Zone")
			self.assertEqual(unknown, "2026-12-07 10:00:00")
			self.assertIsNone(control.in_support_time(None, "Europe/London"))

	def test_vest_admin_is_sold_like_the_other_apps(self):
		user = self.item("Users", "User")
		server_script = self.item("Build", "Server Script")
		# Frappe's core (users' own settings, files, comments...) is never a checkbox
		self.assertFalse(frappe.db.exists("Vest Permission Item", {"app": "frappe", "module": "Core"}))
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			client = self.people_client("admin")  # its plan ticks nothing
			nothing = control.build_entitlement(client)
			plan = frappe.get_doc("Vest Plan", client.plan)
			plan.append("items", {"item": user})
			plan.save()
			users = control.build_entitlement(client)

		self.assertIn("frappe", nothing["sold_apps"])
		self.assertNotIn("frappe", nothing["products"])
		self.assertIn("Users", nothing["menu_only_modules"])
		self.assertIn(user, nothing["menu_only_items"])
		self.assertNotIn("User", nothing["denied"]["DocType"])  # every app needs it: menus only
		self.assertIn("Server Script", nothing["denied"]["DocType"])  # a tool: closed
		self.assertIn("Server Script", nothing["admin_tools"])
		self.assertNotIn(server_script, nothing["menu_only_items"])
		self.assertIn("frappe", users["products"])
		self.assertIn("Users", users["modules"])
		self.assertEqual(control.access_summary(users)["included_apps"], "Vest Admin")

	def test_vest_admin_starts_ticked_in_every_plan(self):
		user = self.item("Users", "User")
		with patch.dict(frappe.conf, {"vest_control_site": 1}):
			plan = frappe.get_doc({"doctype": "Vest Plan", "plan_name": "_Test Admin Plan"}).insert()
			control._tick_in_every_plan([user])
		self.assertIn(user, [row.item for row in frappe.get_doc("Vest Plan", plan.name).items])
