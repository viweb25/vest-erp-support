"""The Vest Support dashboard: every client workspace, which apps it pays for, its payments and the
people who use it.

Control site only, for Vest staff (System Manager). Drawn by vest_support.bundle.js on the
`vest-support` page, which is also the desk's home there.
"""

from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	date_diff,
	flt,
	get_datetime,
	get_first_day,
	get_last_day,
	getdate,
	today,
)

from vest_support import control
from company_erp.branding import APP_BRANDING
from vest_support.branding import HOME

# The four client apps, in the order clients see them.
APPS = ("erpnext", "crm", "hrms", control.ADMIN_APP)
# The colour of each app's logo.
APP_TONES = {"erpnext": "blue", "crm": "purple", "hrms": "green", control.ADMIN_APP: "teal"}
APP_SHORT = {"erpnext": "ERP", "crm": "CRM", "hrms": "HR", control.ADMIN_APP: "Admin"}
PERIOD_MONTHS = {"Monthly": 1, "Quarterly": 3, "Half-yearly": 6, "Yearly": 12}
# Days before a trial or a paid period ends when the dashboard starts to mention it.
SOON = 7
# How many of the people who used client apps last the dashboard names.
RECENT_PEOPLE = 8


def set_home_page():
	"""Open the dashboard when Vest staff open the desk (hook: after_migrate, control site only)."""
	if control.is_control_site() and frappe.db.get_default("desktop:home_page") != HOME:
		frappe.db.set_default("desktop:home_page", HOME)
		frappe.clear_cache()  # each user's cached defaults hold the old home page


@frappe.whitelist()
def get_dashboard() -> dict:
	control.require_control_site()
	frappe.only_for("System Manager")
	day = getdate(today())

	catalogue = frappe.get_all(
		"Vest Permission Item", filters={"removed": 0}, fields=["name", "app", "module"]
	)
	item_app = {item.name: item.app for item in catalogue}
	item_module = {item.name: item.module for item in catalogue}
	app_items = Counter(item.app for item in catalogue)
	app_modules = defaultdict(set)
	for item in catalogue:
		app_modules[item.app].add(item.module)

	plans = {
		plan.name: plan
		for plan in frappe.get_all(
			"Vest Plan",
			fields=["name", "price", "billing_period", "disabled", "is_trial_plan", "description"],
			order_by="price asc, name asc",
		)
	}
	plan_items = defaultdict(set)
	for row in frappe.get_all(
		"Vest Plan Item", filters={"parenttype": "Vest Plan"}, fields=["parent", "item"]
	):
		plan_items[row.parent].add(row.item)
	overrides = defaultdict(list)
	for row in frappe.get_all(
		"Vest Client Override",
		filters={"parenttype": "Vest Client"},
		fields=["parent", "item", "allow", "price"],
	):
		overrides[row.parent].append(row)

	people, recent = _people(
		frappe.get_all(
			"Vest Client User",
			filters={"enabled_in_workspace": 1},
			fields=["name", "client", "full_name", "email", "last_login", "last_active"],
		),
		day,
	)

	payments = frappe.get_all(
		"Vest Client Payment",
		filters={"parenttype": "Vest Client"},
		fields=["parent", "payment_date", "amount", "mode", "reference", "covers_until"],
		order_by="payment_date desc, creation desc",
	)

	clients = []
	for client in frappe.get_all(
		"Vest Client",
		fields=[
			"name",
			"client_name",
			"site_name",
			"contact_email",
			"status",
			"plan",
			"paid_until",
			"grace_days",
			"workspace_status",
			"workspace_owner",
			"sync_status",
			"creation",
		],
		order_by="creation desc",
	):
		allowed = set(plan_items[client.plan])
		for row in overrides[client.name]:
			if row.allow:
				allowed.add(row.item)
			else:
				allowed.discard(row.item)
		allowed &= item_app.keys()
		ticked = Counter(item_app[item] for item in allowed)
		modules = defaultdict(set)
		for item in allowed:
			modules[item_app[item]].add(item_module[item])
		state, tone = _state(client, day)
		plan = plans.get(client.plan)
		clients.append(
			{
				"name": client.name,
				"title": client.client_name,
				"site": client.site_name,
				"url": _workspace_url(client.site_name),
				"plan": client.plan,
				"status": client.status,
				"state": state,
				"tone": tone,
				"paid_until": client.paid_until,
				"days_left": date_diff(client.paid_until, day) if client.paid_until else None,
				"owner": client.workspace_owner or client.contact_email,
				"people": people[client.name]["total"],
				"active_today": people[client.name]["today"],
				"access_failed": _access_failed(client.sync_status),
				"sync_status": client.sync_status,
				"monthly": _monthly(plan, overrides[client.name]),
				"apps": [
					{
						"app": app,
						"on": ticked[app],
						"total": app_items[app],
						"modules": len(modules[app]),
						"all_modules": len(app_modules[app]),
					}
					for app in APPS
				],
			}
		)

	titles = {c["name"]: c["title"] for c in clients}
	return {
		"currency": frappe.db.get_default("currency"),
		"kpis": _kpis(clients, payments, day),
		"apps": _apps(clients, app_items, app_modules),
		"clients": clients,
		"attention": _attention(clients),
		"payments": [
			{**row, "client": row.parent, "title": titles.get(row.parent), "amount": flt(row.amount)}
			for row in payments[:6]
		],
		"recent_people": [
			{
				"name": row.name,
				"full_name": row.full_name or row.email,
				"email": row.email,
				"client": row.client,
				"title": titles.get(row.client) or row.client,
				"seen": _seen(row),
			}
			for row in recent
		],
		"plans": [
			{
				"name": plan.name,
				"price": flt(plan.price),
				"period": plan.billing_period,
				"disabled": plan.disabled,
				"trial": plan.is_trial_plan,
				"clients": sum(1 for c in clients if c["plan"] == plan.name),
				"apps": sorted(
					{item_app[item] for item in plan_items[plan.name] if item in item_app},
					key=APPS.index,
				),
			}
			for plan in plans.values()
		],
		"app_info": {
			app: {
				"title": APP_BRANDING[app]["title"],
				"short": APP_SHORT[app],
				"logo": APP_BRANDING[app]["logo"],
				"tone": APP_TONES[app],
			}
			for app in APPS
		},
	}


def _state(client, day) -> tuple[str, str]:
	"""Where a client's subscription stands, for people: a label and a colour."""
	if client.workspace_status in ("Pending", "Provisioning"):
		return _("Setting up"), "purple"
	if client.workspace_status == "Failed":
		return _("Setup failed"), "red"
	if client.status == "Suspended":
		return _("Suspended"), "orange"
	if client.status == "Cancelled":
		return _("Cancelled"), "gray"
	if client.paid_until:
		paid_until = getdate(client.paid_until)
		if day > add_days(paid_until, client.grace_days or 0):
			return (_("Trial ended") if client.status == "Trial" else _("Expired")), "red"
		if day > paid_until:
			return _("In grace period"), "yellow"
	if client.status == "Trial":
		return _("Trial"), "blue"
	return _("Active"), "green"


def _monthly(plan, overrides) -> float:
	"""What a client pays per month: its plan, plus add-ons priced on the client."""
	if not plan:
		return 0.0
	price = flt(plan.price) / PERIOD_MONTHS.get(plan.billing_period, 1)
	return price + sum(flt(row.price) for row in overrides if row.allow)


def _paying(client) -> bool:
	return client["status"] == "Active" and client["tone"] in ("green", "yellow")


def _kpis(clients, payments, day) -> list[dict]:
	month = (get_first_day(day), get_last_day(day))
	this_month = [p for p in payments if month[0] <= getdate(p.payment_date) <= month[1]]
	paying = [c for c in clients if _paying(c)]
	trials = [c for c in clients if c["status"] == "Trial" and c["tone"] == "blue"]
	ending = [c for c in trials if c["days_left"] is not None and c["days_left"] <= SOON]
	people = sum(c["people"] for c in clients)
	active = sum(c["active_today"] for c in clients)
	return [
		{
			"key": "clients",
			"label": _("Client workspaces"),
			"value": len(clients),
			"kind": "number",
			"icon": "building-2",
			"tone": "orange",
			"sub": _("{0} paying").format(len(paying)),
			"route": ["List", "Vest Client"],
		},
		{
			"key": "revenue",
			"label": _("Monthly revenue"),
			"value": sum(c["monthly"] for c in paying),
			"kind": "currency",
			"icon": "trending-up",
			"tone": "green",
			"sub": _("From 1 paying client")
			if len(paying) == 1
			else _("From {0} paying clients").format(len(paying)),
			"route": ["List", "Vest Client", {"status": "Active"}],
		},
		{
			"key": "trials",
			"label": _("On trial"),
			"value": len(trials),
			"kind": "number",
			"icon": "hourglass",
			"tone": "blue",
			"sub": _("{0} end this week").format(len(ending)) if ending else _("None ending this week"),
			"route": ["List", "Vest Client", {"status": "Trial"}],
		},
		{
			"key": "payments",
			"label": _("Received this month"),
			"value": sum(flt(p.amount) for p in this_month),
			"kind": "currency",
			"icon": "wallet",
			"tone": "purple",
			"sub": _("1 payment") if len(this_month) == 1 else _("{0} payments").format(len(this_month)),
			"route": ["List", "Vest Client"],
		},
		{
			"key": "people",
			"label": _("Client users"),
			"value": people,
			"kind": "number",
			"icon": "users",
			"tone": "teal",
			"sub": _("{0} active today").format(active) if active else _("Nobody active today"),
			"route": ["List", "Vest Client User", {"enabled_in_workspace": 1}],
		},
	]


def _people(rows, day) -> tuple[dict, list]:
	"""Users per client (all of them, and those active today) and who used the apps last."""
	counts = defaultdict(Counter)
	for row in rows:
		counts[row.client]["total"] += 1
		if _seen(row) and getdate(_seen(row)) == day:
			counts[row.client]["today"] += 1
	seen = [row for row in rows if _seen(row)]
	recent = sorted(seen, key=lambda row: get_datetime(_seen(row)), reverse=True)
	return counts, recent[:RECENT_PEOPLE]


def _seen(person):
	"""When a person last used a client's apps, or signed in when that wasn't recorded."""
	return person.last_active or person.last_login


def _apps(clients, app_items, app_modules) -> list[dict]:
	"""Each client app: how many live clients have it, and how big its menu is."""
	live = [c for c in clients if c["tone"] not in ("gray", "red", "purple")]
	return [
		{
			"app": app,
			"clients": sum(1 for c in live if _has(c, app)),
			"live": len(live),
			"modules": len(app_modules[app]),
			"items": app_items[app],
		}
		for app in APPS
	]


def _has(client, app) -> bool:
	return any(row["app"] == app and row["on"] for row in client["apps"])


def _attention(clients) -> list[dict]:
	"""What Vest staff should look at: subscriptions running out, setups and access not applied."""
	items = []
	for c in clients:
		days = c["days_left"]
		if c["tone"] == "red":
			text = _("Workspace setup failed") if c["state"] == _("Setup failed") else c["state"]
			items.append({"client": c, "icon": "circle-alert", "tone": "red", "text": text})
		elif c["tone"] == "yellow":
			items.append(
				{"client": c, "icon": "wallet", "tone": "yellow", "text": _("Payment due, in grace period")}
			)
		elif c["tone"] in ("green", "blue") and days is not None and days <= SOON:
			what = _("Trial ends") if c["status"] == "Trial" else _("Paid period ends")
			when = _("today") if days == 0 else _("in {0} days").format(days) if days > 1 else _("tomorrow")
			items.append({"client": c, "icon": "calendar-clock", "tone": "blue", "text": f"{what} {when}"})
		elif c["tone"] == "purple":
			items.append({"client": c, "icon": "loader", "tone": "purple", "text": c["state"]})
		if c["tone"] in ("green", "blue", "yellow") and c["access_failed"]:
			items.append(
				{
					"client": c,
					"icon": "triangle-alert",
					"tone": "orange",
					"text": _("Access not applied: {0}").format(c["sync_status"]),
				}
			)
	return [
		{
			"client": item["client"]["name"],
			"title": item["client"]["title"],
			"icon": item["icon"],
			"tone": item["tone"],
			"text": item["text"],
		}
		for item in items
	]


def _access_failed(sync_status: str | None) -> bool:
	"""Whether sending the client's access to its workspace failed (control.push)."""
	waiting = (_("Pending"), _("Awaiting workspace setup"))
	return bool(sync_status) and not sync_status.startswith(_("Applied")) and sync_status not in waiting


def _workspace_url(site: str | None) -> str | None:
	if not site:
		return None
	from vest_support.onboarding import workspace_origin

	return workspace_origin(site)
