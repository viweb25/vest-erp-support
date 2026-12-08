"""Vest Support: the control site for client workspaces.

The control site owns client registrations, plan and policy catalogue, and the Support
dashboard. Workspaces can pull their policies over HTTPS or use the explicit same-Bench mode.
"""

import json
import os
from collections import defaultdict
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from filelock import FileLock
from frappe import _
from frappe.utils import get_datetime, get_system_timezone, now_datetime
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

from company_erp.features import CRM_SCREENS

from company_erp.workspaces import ADMIN_APP, CLIENT_APPS, SITE_NAME, is_control_site

# Apps whose menus become the checkboxes.
SOLD_APPS = (*CLIENT_APPS, ADMIN_APP)
# Apps with their own front end. Switched off completely when nothing in them is ticked.
SEPARATE_APPS = ("hrms", "crm")
# ERPNext modules every client site needs (company, users, letterheads...). Never limited.
ALWAYS_ON_MODULES = {"Setup", "Portal"}
LINK_TYPES = ("DocType", "Report", "Page", "Workspace", "Dashboard", "URL")

# Clearer names for modules whose own name is technical.
MODULE_LABELS = {
	"FCRM": "Leads and deals",
	"Build": "Build and customise",
	"Geo": "Countries and currencies",
	"Users": "Users and permissions",
}

# Vest Admin's tools: screens that only a workspace's administrators use. An unticked tool is
# closed, even where another screen links to it. Vest Admin's other menu items (users, roles, files,
# email accounts, print formats, countries, to-dos...) are used by every app and every form, so
# unticking them only takes them off the menus.
ADMIN_TOOLS = frozenset(
	{
		# Automation
		"Assignment Rule",
		"Auto Email Report",
		"Auto Repeat",
		"Automation Flow",
		"Automation Trigger Queue",
		"Milestone",
		# Build
		"Bulk Update",
		"Client Script",
		"Custom Field",
		"Customize Form",
		"DocType Layout",
		"Global Search Settings",
		"Navbar Settings",
		"Package",
		"Package Import",
		"Property Setter",
		"Server Script",
		"Translation",
		# Data
		"Data Export",
		"Document Naming Rule",
		"Document Naming Settings",
		"DuckDB Sync",
		# Email
		"Email Domain",
		"Email Queue",
		"Unhandled Email",
		# Flow
		"Flow Agent",
		"Flow Knowledge Base",
		"Flow Knowledge Settings",
		"Flow Knowledge Source",
		"Flow Model",
		"Flow Provider",
		"Flow Run",
		"Flow Session",
		"Flow Tool",
		"Flow Trigger",
		# Integrations
		"Connected App",
		"Google Calendar",
		"Google Contacts",
		"Google Settings",
		"LDAP Settings",
		"OAuth Client",
		"OAuth Provider Settings",
		"Push Notification Settings",
		"Social Login Key",
		"Webhook",
		# Studio
		"Studio AI Session",
		"Studio App",
		"Studio Component",
		"Studio Page",
		"Studio Settings",
		# System
		"API Request Log",
		"Access Log",
		"Error Log",
		"Patch Log",
		"RQ Job",
		"RQ Worker",
		"Scheduled Job Log",
		"Scheduled Job Type",
		"System Health Report",
		"System Settings",
		"View Log",
		# Users
		"Module Profile",
		"Permission Inspector",
		"Role Permission for Page and Report",
		"Role Profile",
		"User Invitation",
		"User Permission",
		"User Type",
		# Website
		"Portal Settings",
		"Web Form",
		"Web Page",
		"Website Script",
		"Website Settings",
		"Website Theme",
		# Workflow
		"Workflow",
		"Workflow Action Master",
		"Workflow Transition Tasks",
	}
)

# A workspace in these states has no site yet, or not a working one.
PENDING_WORKSPACE = ("Pending", "Provisioning", "Failed")
# The client apps' own front ends, which Vest Support's site doesn't use.
CLIENT_APP_ROUTES = ("/crm", "/hrms", "/hr", "/jobs")


def require_control_site():
	if not is_control_site():
		frappe.throw(_("Clients and plans are managed in Vest Support only."), frappe.PermissionError)


def item_key(module: str, link_type: str, link_to: str) -> str:
	return f"{module} | {link_type} | {link_to}"


# ---------------------------------------------------------------------------------------------
# Catalogue: the checkboxes
# ---------------------------------------------------------------------------------------------


def sync_catalogue():
	"""Make Vest Permission Item match the apps' menus (hook: after_migrate, control site only).

	Items that left a menu are marked Removed rather than deleted, so plans that tick them still
	save. Never touches plans or clients.
	"""
	if not is_control_site() or not frappe.db.table_exists("Vest Permission Item"):
		return

	wanted = {}
	for entry in _menu_entries():
		wanted[item_key(entry["module"], entry["link_type"], entry["link_to"])] = entry

	existing = {d.name: d for d in frappe.get_all("Vest Permission Item", fields=["*"])}
	admin_is_new = not any(row.app == ADMIN_APP for row in existing.values())
	added_admin_items = []
	for name, entry in wanted.items():
		values = {**entry, "removed": 0}
		if name in existing:
			row = existing[name]
			changed = {k: v for k, v in values.items() if row.get(k) != v}
			if changed:
				frappe.db.set_value("Vest Permission Item", name, changed, update_modified=False)
		else:
			frappe.get_doc({"doctype": "Vest Permission Item", **values}).insert(
				set_name=name, ignore_permissions=True
			)
			if entry["app"] == ADMIN_APP:
				added_admin_items.append(name)
	for name, row in existing.items():
		if name not in wanted and not row.removed:
			frappe.db.set_value("Vest Permission Item", name, "removed", 1, update_modified=False)

	if admin_is_new and added_admin_items:
		_tick_in_every_plan(added_admin_items)


def _tick_in_every_plan(items: list[str]):
	"""Client System Managers had all of Vest Admin before it was sold, so the first time its menu
	items join the catalogue they start ticked in every plan: clients keep what they had, and Vest
	staff untick what a plan doesn't sell. Saving a plan sends it to its clients."""
	for name in frappe.get_all("Vest Plan", pluck="name"):
		plan = frappe.get_doc("Vest Plan", name)
		for item in items:
			plan.append("items", {"item": item})
		plan.save(ignore_permissions=True)


def _menu_entries():
	installed = set(frappe.get_installed_apps())
	order = 0
	for app in SOLD_APPS:
		if app not in installed:
			continue
		modules = [module for module in frappe.get_module_list(app) if module not in ALWAYS_ON_MODULES]
		module_order = {module: index for index, module in enumerate(modules)}
		sidebars = frappe.get_all(
			"Sidebar",
			filters={"app": app, "module": ("is", "set")},
			fields=["name", "module"],
		)
		sidebars.sort(key=lambda s: (module_order.get(s.module, len(module_order)), s.name))
		covered = defaultdict(set)
		for sidebar in sidebars:
			if sidebar.module in ALWAYS_ON_MODULES:
				continue
			section = None
			for item in frappe.get_all(
				"Sidebar Item",
				filters={"parent": sidebar.name, "parenttype": "Sidebar"},
				fields=["type", "link_type", "link_to", "label", "url", "child"],
				order_by="idx",
			):
				if item.type == "Section Break":
					section = item.label
					continue
				if item.type != "Link" or item.link_type not in LINK_TYPES:
					continue
				target = item.url if item.link_type == "URL" else item.link_to
				if not target:
					continue
				if item.link_type == "URL":
					if not target.startswith("/") or target.startswith("//"):
						continue
				elif not frappe.db.exists(item.link_type, target):
					continue
				covered[sidebar.module].add((item.link_type, target))
				order += 1
				yield _entry(
					app,
					sidebar.module,
					section if item.child else None,
					item.label or target,
					item.link_type,
					target,
					order,
				)
		if app == "crm":
			for section, link_type, target, label, _route in CRM_SCREENS:
				if link_type == "URL" or frappe.db.exists(link_type, target):
					order += 1
					covered["FCRM"].add((link_type, target))
					yield _entry(app, "FCRM", section, label, link_type, target, order)
		for module in modules:
			if covered[module] or app == ADMIN_APP:
				# Vest Admin is its menus only: Frappe's modules without one (Core, Desk, Custom)
				# hold what every app needs, and are never limited.
				continue
			# Some shipped modules have no sidebar, but can still expose screens in Desk.
			for link_type, filters, section in (
				("DocType", {"istable": 0}, "Records"),
				("Report", {"disabled": 0}, "Reports"),
				("Page", {}, "Pages"),
			):
				for target in frappe.get_all(
					link_type, filters={"module": module, **filters}, pluck="name", order_by="name"
				):
					order += 1
					yield _entry(app, module, section, target, link_type, target, order)


def _entry(app, module, section, label, link_type, target, order):
	return {
		"app": app,
		"module": module,
		"section": section,
		"label": label,
		"link_type": link_type,
		"link_to": target,
		"sort_order": order,
	}


@frappe.whitelist()
def get_permission_tree() -> list[dict]:
	"""The checkboxes, as apps > modules > sections > items, for the plan and client forms."""
	require_control_site()
	frappe.only_for("System Manager")
	from company_erp.branding import APP_BRANDING

	apps: dict[str, dict] = {}
	for item in frappe.get_all(
		"Vest Permission Item",
		filters={"removed": 0},
		fields=["name", "label", "app", "module", "section", "link_type"],
		order_by="sort_order",
	):
		app = apps.setdefault(
			item.app,
			{
				"app": item.app,
				"title": APP_BRANDING.get(item.app, {}).get("title", item.app),
				"note": _(
					"Unticked Vest Admin screens leave the client's menus. Its tools (scripts, "
					"customisation, workflows, website, integrations and the like), reports and "
					"pages are closed too; screens every app needs, such as users, files and print "
					"formats, stay open."
				)
				if item.app == ADMIN_APP
				else None,
				"modules": {},
			},
		)
		module = app["modules"].setdefault(
			item.module,
			{"module": item.module, "label": _(MODULE_LABELS.get(item.module, item.module)), "sections": {}},
		)
		section = module["sections"].setdefault(item.section or "", {"label": item.section, "items": []})
		section["items"].append({"name": item.name, "label": _(item.label), "link_type": item.link_type})

	return [
		{
			**app,
			"modules": [
				{**module, "sections": list(module["sections"].values())}
				for module in app["modules"].values()
			],
		}
		for app in apps.values()
	]


# ---------------------------------------------------------------------------------------------
# Entitlement: what one client may use
# ---------------------------------------------------------------------------------------------


def allowed_items(client) -> set[str]:
	items = set(frappe.get_all("Vest Plan Item", filters={"parent": client.plan}, pluck="item"))
	for row in client.overrides:
		if row.allow:
			items.add(row.item)
		else:
			items.discard(row.item)
	return items


def build_entitlement(client) -> dict:
	catalogue = frappe.get_all(
		"Vest Permission Item",
		filters={"removed": 0},
		fields=["name", "app", "module", "link_type", "link_to"],
	)
	allowed = allowed_items(client)

	allowed_targets = {(i.link_type, i.link_to) for i in catalogue if i.name in allowed}
	denied: dict[str, set[str]] = {t: set() for t in LINK_TYPES}
	for i in catalogue:
		if (i.link_type, i.link_to) not in allowed_targets and not is_menu_only(i):
			denied[i.link_type].add(i.link_to)

	apps = {i.app for i in catalogue if i.name in allowed}
	modules = {i.module for i in catalogue if i.name in allowed}
	managed_modules = {i.module for i in catalogue}
	# Every module of the client apps, also those no menu lists (such as HR's core).
	managed_modules.update(
		name
		for name in frappe.get_all("Module Def", filters={"app_name": ("in", CLIENT_APPS)}, pluck="name")
		if name not in ALWAYS_ON_MODULES
	)
	admin_doctypes = {i.link_to for i in catalogue if i.app == ADMIN_APP and i.link_type == "DocType"}

	return {
		"client": client.client_name,
		"plan": client.plan,
		"status": client.status,
		"paid_until": str(client.paid_until) if client.paid_until else None,
		"grace_days": client.grace_days or 0,
		"apps": sorted(apps & set(SEPARATE_APPS)),
		"products": sorted(apps),
		"managed_apps": sorted(set(SEPARATE_APPS) & set(frappe.get_installed_apps())),
		"modules": sorted(modules),
		"managed_modules": sorted(managed_modules),
		"denied": {t: sorted(v) for t, v in denied.items()},
		"allowed_targets": {t: sorted(n for k, n in allowed_targets if k == t) for t in LINK_TYPES},
		"items": sorted(allowed & {i.name for i in catalogue}),
		"managed_items": sorted(i.name for i in catalogue),
		# Apps sold through these checkboxes: each is open only when something in it is ticked.
		"sold_apps": sorted({i.app for i in catalogue}),
		# Vest Admin: its modules only leave the menus, its tools close when unticked (see
		# ADMIN_TOOLS), and the rest of its items are menu entries only.
		"menu_only_modules": sorted({i.module for i in catalogue if i.app == ADMIN_APP}),
		"menu_only_items": sorted(i.name for i in catalogue if is_menu_only(i)),
		"admin_tools": sorted(admin_doctypes & ADMIN_TOOLS),
	}


def is_menu_only(item) -> bool:
	"""A Vest Admin screen that every app uses (users, files, print formats...): unticking it takes
	it off the menus but never closes it."""
	return item.app == ADMIN_APP and item.link_type == "DocType" and item.link_to not in ADMIN_TOOLS


def push(client) -> tuple[bool, str]:
	"""Write a client's entitlement to its site. Returns success and a status for the client form."""
	require_control_site()
	path = client_site_config_path(client.site_name)
	if not path:
		return False, _("Site not found on this server")
	lock = os.path.join(os.path.dirname(path), "locks", "site_config.lock")
	with FileLock(lock, timeout=30):
		with open(path) as current:
			config = json.load(current)
		if config.get("vest_control_site") or config.get("db_name") == frappe.conf.db_name:
			return False, _("The selected site is reserved for Vest Support")
		if config.get("vest_entitlement", {}).get("client_id") not in (None, client.name):
			return False, _("This site is already registered to another client")
		access = build_entitlement(client)
		access["client_id"] = client.name
		config["vest_entitlement"] = access
		# Publish a complete file so concurrent web requests never see partially written JSON.
		with NamedTemporaryFile(mode="w", dir=os.path.dirname(path), delete=False) as output:
			pending = output.name
			try:
				json.dump(config, output, indent=1, sort_keys=True)
				output.flush()
				os.replace(pending, path)
			finally:
				if os.path.exists(pending):
					os.unlink(pending)
	return True, _("Applied {0}").format(now_datetime().strftime("%Y-%m-%d %H:%M"))


def queue_push(client):
	if client.workspace_status in PENDING_WORKSPACE:
		client.db_set("sync_status", _("Awaiting workspace setup"), update_modified=False)
		return
	if remote_digest(client.site_name):
		from company_erp.support_connector import policy_revision

		policy = {**build_entitlement(client), "client_id": client.name}
		values = access_summary(policy)
		if client.applied_policy_revision != policy_revision(policy):
			values["sync_status"] = _("Pending")
		client.db_set(values, update_modified=False)
		return
	if not client_site_config_path(client.site_name):
		message = (
			_("Site not found on this server") if same_bench_enabled() else _("Connector not configured")
		)
		client.db_set("sync_status", message, update_modified=False)
		return
	client.db_set("sync_status", _("Pending"), update_modified=False)
	frappe.enqueue("vest_support.control.push_client", name=client.name, enqueue_after_commit=True)


def push_client(name):
	require_control_site()
	# Lock the control record before reading it so delayed jobs publish the latest saved access.
	if not frappe.db.get_value("Vest Client", name, "name", for_update=True):
		return
	client = frappe.get_doc("Vest Client", name)
	if client.workspace_status in PENDING_WORKSPACE or remote_digest(client.site_name):
		return
	# A plan change reaches its clients here without saving them, so refresh their summary too.
	client.db_set(
		{"sync_status": push(client)[1], **access_summary(build_entitlement(client))},
		update_modified=False,
	)


def access_summary(entitlement: dict) -> dict:
	"""What a client form shows under Access on the client site."""
	from company_erp.branding import APP_BRANDING

	order = ("erpnext", "crm", "hrms", ADMIN_APP)
	products = sorted(entitlement["products"], key=lambda app: order.index(app) if app in order else 9)
	return {
		"included_apps": ", ".join(APP_BRANDING[app]["title"] for app in products) or _("No apps"),
		"included_modules": ", ".join(entitlement["modules"]),
	}


def push_clients(filters: dict | None = None):
	for name in frappe.get_all("Vest Client", filters=filters or {}, pluck="name"):
		queue_push(frappe.get_doc("Vest Client", name))


def retry_pending_access():
	if is_control_site() and same_bench_enabled():
		for client in frappe.get_all(
			"Vest Client", filters={"sync_status": _("Pending")}, fields=["name", "site_name"]
		):
			if not remote_digest(client.site_name):
				queue_push(frappe.get_doc("Vest Client", client.name))


def remote_digest(site, *, fresh=False):
	config = frappe.get_site_config() if fresh else frappe.conf
	value = (config.get("vest_workspace_sync_keys") or {}).get(site)
	return value if isinstance(value, str) else None


def remote_people_enabled(site):
	return site in (frappe.conf.get("vest_workspace_people_sites") or [])


def same_bench_enabled():
	return bool(frappe.conf.get("vest_support_same_bench"))


def client_site_config_path(site: str | None) -> str | None:
	"""Path of a client site's site_config.json, or None if there is no such site on this bench."""
	site = (site or "").strip().lower()
	if (
		not same_bench_enabled()
		or remote_digest(site)
		or not SITE_NAME.fullmatch(site)
		or site == frappe.local.site
	):
		return None
	sites_path = os.path.realpath(frappe.local.sites_path)
	path = os.path.join(sites_path, site, "site_config.json")
	if os.path.realpath(path) != path or not os.path.isfile(path):
		return None
	return path


def read_workspace_users(client) -> list[dict] | None:
	"""Everyone who can sign in to a client's apps (the workspace's System Users), read from the
	workspace's own database with its own credentials. None when the workspace can't be read.

	A workspace keeps times in its own time zone; they come back in Vest Support's."""
	require_control_site()
	path = client_site_config_path(client.site_name)
	if not path or client.workspace_status in PENDING_WORKSPACE:
		return None
	with open(path) as source:
		site = json.load(source)
	if site.get("vest_control_site") or site.get("db_name") == frappe.conf.db_name:
		frappe.throw(_("This site is reserved for Vest Support."), frappe.PermissionError)
	if not site.get("db_name") or not site.get("db_password"):
		return None

	from frappe.database import get_db

	db = get_db(
		socket=site.get("db_socket", frappe.conf.db_socket),
		host=site.get("db_host", frappe.conf.db_host),
		port=site.get("db_port", frappe.conf.db_port),
		user=site.get("db_user") or site["db_name"],
		password=site["db_password"],
		cur_db_name=site["db_name"],
	)
	try:
		users = db.sql(
			"""select name as email, full_name, enabled, last_login, last_active
			   from `tabUser`
			   where user_type = 'System User' and name not in ('Administrator', 'Guest')""",
			as_dict=True,
		)
		zone = db.sql(
			"""select value from `tabSingles`
			   where doctype = 'System Settings' and field = 'time_zone'"""
		)
	finally:
		db.close()
	zone = zone[0][0] if zone else None
	for user in users:
		user.last_login = in_support_time(user.last_login, zone)
		user.last_active = in_support_time(user.last_active, zone)
	return users


def in_support_time(moment, zone: str | None):
	"""A workspace's date and time (in its time zone `zone`) as Vest Support's clock shows it."""
	ours = get_system_timezone()
	if not moment or not zone or zone == ours:
		return moment
	try:
		theirs, mine = ZoneInfo(zone), ZoneInfo(ours)
	except ZoneInfoNotFoundError, ValueError:
		return moment
	return get_datetime(moment).replace(tzinfo=theirs).astimezone(mine).replace(tzinfo=None)


# ---------------------------------------------------------------------------------------------
# Vest Support's own site shows Vest Support only
# ---------------------------------------------------------------------------------------------


def check_control_request():
	"""On Vest Support, the client apps are installed (their menus become the checkboxes) but not
	used: their pages and the client workspace page lead to Vest Support's dashboard (hook:
	before_request). The shared sign-in address, which is the same site, keeps its own rules
	(onboarding.py)."""
	if not is_control_site() or frappe.request.method not in ("GET", "HEAD"):
		return
	from vest_support.onboarding import public_entry

	if public_entry():
		return
	path = frappe.request.path.rstrip("/") or "/"
	client_app = any(path == route or path.startswith(route + "/") for route in CLIENT_APP_ROUTES)
	if client_app or (path == "/vest" and frappe.session.user != "Guest"):
		raise HTTPException(response=redirect("/desk", 302))
