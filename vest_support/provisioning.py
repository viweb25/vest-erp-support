"""Provision verified workspaces from a trusted bench process."""

import os
import re
import secrets
from datetime import date, timedelta
from html import escape
from pathlib import Path

import frappe
from filelock import FileLock, Timeout
from frappe import _
from frappe.desk.page.setup_wizard.setup_wizard import get_setup_stages, process_setup_stages
from frappe.geo.country_info import get_country_info

from vest_support import control
from company_erp.entitlement import sync_users
from vest_support.onboarding import entry_origin, workspace_origin, workspace_site

APPS = (*control.CLIENT_APPS, "company_erp")
# The owner sets up their own workspace: users and roles, email, printing (System Manager), and
# works in every app. The plan's limits still apply to them; only Administrator is unlimited.
# Client System Managers can't run server-side code as long as server scripts stay off in
# common_site_config.json (deploy guide, security checklist).
OWNER_ROLES = (
	"System Manager",
	"Accounts Manager",
	"Sales Manager",
	"Purchase Manager",
	"Stock Manager",
	"Projects Manager",
	"Manufacturing Manager",
	"Quality Manager",
	"Support Team",
	"HR Manager",
	"HR User",
	"Employee",
	"Sales User",
)

# First day of the financial year where it isn't 1 January, as ERPNext's setup wizard suggests it
# (erpnext.setup.fiscal_years in erpnext/public/js/setup_wizard.js). The year ends a day before
# the next one starts.
FISCAL_YEAR_STARTS = {
	"Afghanistan": (12, 21),
	"Australia": (7, 1),
	"Bangladesh": (7, 1),
	"Costa Rica": (10, 1),
	"Egypt": (7, 1),
	"Ethiopia": (7, 8),
	"Hong Kong": (4, 1),
	"India": (4, 1),
	"Iran": (6, 23),
	"Kenya": (7, 1),
	"Malaysia": (7, 1),
	"Myanmar": (4, 1),
	"Nepal": (7, 16),
	"New Zealand": (4, 1),
	"Pakistan": (7, 1),
	"Singapore": (4, 1),
	"South Africa": (3, 1),
	"United Kingdom": (4, 1),
}


def fiscal_year(country: str, on: date) -> tuple[str, str]:
	"""Start and end of the country's financial year that contains `on`."""
	month, day = FISCAL_YEAR_STARTS.get(country, (1, 1))
	start = date(on.year, month, day)
	if start > on:
		start = date(on.year - 1, month, day)
	end = date(start.year + 1, month, day) - timedelta(days=1)
	return start.isoformat(), end.isoformat()


def provision_pending(retry_failed=False):
	"""Run from the control bench with the provisioning credentials in its environment."""
	control.require_control_site()
	if not control.same_bench_enabled():
		raise RuntimeError("Same-Bench provisioning is disabled.")
	if getattr(frappe.local, "request", None):
		raise RuntimeError("Run provisioning from the bench CLI.")
	password = os.environ.get("VEST_PROVISION_DB_PASSWORD")
	if not password:
		raise RuntimeError("VEST_PROVISION_DB_PASSWORD is required for workspace provisioning.")
	states = ["Pending", "Provisioning"]
	if retry_failed:
		states.append("Failed")
	# Scheduled every minute while creating one workspace takes several: a run that finds another
	# one busy exits, and a later run picks up whatever is still waiting.
	lock_path = os.path.abspath(frappe.get_site_path("locks", "vest_provision.lock"))
	os.makedirs(os.path.dirname(lock_path), exist_ok=True)
	lock = FileLock(lock_path)
	try:
		lock.acquire(timeout=0)
	except Timeout:
		print("Another provisioning run is in progress.")
		return
	try:
		for name in frappe.get_all(
			"Vest Client",
			filters={"workspace_status": ("in", states)},
			pluck="name",
			order_by="creation",
		):
			try:
				_provision(name, password)
			except Exception:
				frappe.db.rollback()
				frappe.db.set_value("Vest Client", name, "workspace_status", "Failed")
				frappe.log_error(title="Vest workspace provisioning failed")
				frappe.db.commit()
	finally:
		lock.release()


def _provision(name, password):
	client = frappe.get_doc("Vest Client", name)
	site = client.site_name
	if site != workspace_site(site.split(".")[0]) or not re.fullmatch(
		r"[a-f0-9]{24}", client.provisioning_id or ""
	):
		raise ValueError("Workspace does not have a valid provisioning record.")
	entitlement = control.build_entitlement(client)
	frappe.db.set_value("Vest Client", name, "workspace_status", "Provisioning")
	frappe.db.commit()
	control_site = frappe.local.site
	sites_path = os.path.abspath(frappe.local.sites_path)
	db_name = "_vest_" + client.provisioning_id
	origin = workspace_origin(site)
	entry = entry_origin()

	try:
		frappe.destroy()
		if not (Path(sites_path) / site).exists():
			_create_site(site, db_name, sites_path, password)
		else:
			frappe.init(site, sites_path=sites_path)
			if frappe.conf.db_name != db_name:
				raise ValueError("Workspace site belongs to a different database.")
			frappe.connect()
			_install_missing_apps()
		if frappe.conf.db_name != db_name:
			raise ValueError("Workspace database does not match its provisioning record.")
		link = _setup_workspace(client, origin, entry, entitlement)
	finally:
		frappe.destroy()
		frappe.init(control_site, sites_path=sites_path)
		frappe.connect()

	frappe.sendmail(
		recipients=[client.contact_email],
		subject=_("Your Vest workspace is ready"),
		message=_("Set your password to open your ERP, HR and CRM workspace.")
		+ f'<p><a href="{escape(link)}">Set password</a></p>',
		now=True,
	)
	frappe.db.set_value("Vest Client", client.name, "workspace_status", "Ready")
	# Refresh from the committed control records in case staff edited the plan during setup.
	control.push_client(client.name)
	frappe.db.commit()


def _create_site(site, db_name, sites_path, password):
	from frappe.installer import _new_site

	if os.path.abspath(os.getcwd()) != sites_path:
		raise RuntimeError("Run site provisioning from the bench sites directory.")
	frappe.init(site, sites_path=sites_path, new_site=True)
	_new_site(
		db_name,
		site,
		db_root_username=os.environ.get("VEST_PROVISION_DB_USER", "root"),
		db_root_password=password,
		admin_password=secrets.token_urlsafe(48),
		install_apps=APPS,
		mariadb_user_host_login_scope=os.environ.get("VEST_PROVISION_DB_USER_HOST", "%"),
	)


def _install_missing_apps():
	from frappe.installer import install_app

	installed = set(frappe.get_installed_apps())
	for app in APPS:
		if app not in installed:
			install_app(app, set_as_patched=True)


def _setup_workspace(client, origin, entry, entitlement):
	from frappe.installer import update_site_config
	from frappe.utils import today
	from frappe.utils.scheduler import enable_scheduler

	update_site_config("host_name", origin)
	if entry:
		update_site_config("vest_entry_url", entry)
	update_site_config("vest_entitlement", entitlement)
	update_site_config("server_script_enabled", 0)
	if not frappe.is_setup_complete():
		fy_start, fy_end = fiscal_year(client.workspace_country, date.fromisoformat(today()))
		args = frappe._dict(
			country=client.workspace_country,
			currency=get_country_info(client.workspace_country).currency,
			timezone=client.workspace_timezone,
			language="English",
			company_name=client.client_name,
			company_abbr=client.site_name.split(".", 1)[0].replace("-", "")[:5].upper(),
			fy_start_date=fy_start,
			fy_end_date=fy_end,
			enable_telemetry=0,
		)
		process_setup_stages(get_setup_stages(args), args)
	frappe.db.set_single_value("Website Settings", {"home_page": "vest", "disable_signup": 1})
	frappe.db.set_single_value("System Settings", "only_allow_system_managers_to_upload_public_files", 1)

	if frappe.db.exists("User", client.contact_email):
		owner = frappe.get_doc("User", client.contact_email)
	else:
		owner = frappe.get_doc(
			doctype="User",
			email=client.contact_email,
			first_name=client.workspace_owner,
			user_type="System User",
			time_zone=client.workspace_timezone,
			send_welcome_email=0,
		)
		owner.append_roles(*frappe.get_all("Role", filters={"name": ("in", OWNER_ROLES)}, pluck="name"))
		owner.insert(ignore_permissions=True)
	enable_scheduler()
	link = owner._reset_password()
	# Hide unpaid modules from the menus before the first sign-in. Saving a user does this through
	# its validate hook, which doesn't reliably run in a site created within this process.
	sync_users()
	frappe.db.commit()
	return link
