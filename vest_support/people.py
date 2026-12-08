"""People in client workspaces, as Vest Support sees them.

Each opted-in workspace sends a people snapshot, or Support reads its users in same-Bench mode.
Vest Client User has one row per person who can sign in to the client's apps, with when they last
signed in and last used the apps. Vest staff see who uses each workspace; they don't change it.

Access is per client: everyone in a workspace gets the client's apps. Users, roles and permissions
inside a workspace stay with the client's own admins (Vest Admin in their workspace).
"""

import frappe
from frappe.utils.synchronization import filelock

from vest_support import control

FIELDS = ["name", "email", "full_name", "enabled_in_workspace", "last_login", "last_active"]


def sync_all():
	"""Read the people of every ready workspace (scheduler, every five minutes)."""
	if (
		not control.is_control_site()
		or not control.same_bench_enabled()
		or not frappe.db.table_exists("Vest Client User")
	):
		return
	for name in _ready_clients():
		try:
			sync_client(name)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Vest: could not read the people of {name}")


@frappe.whitelist(methods=["POST"])
def refresh(client: str | None = None) -> dict:
	"""Read the people of one client's workspace now, or of every workspace (the Users list)."""
	control.require_control_site()
	frappe.only_for("System Manager")
	names = [client] if client else _ready_clients()
	unreachable, scheduled = [], []
	for name in names:
		client_doc = frappe.get_doc("Vest Client", name)
		client_doc.check_permission("read")
		if control.remote_digest(client_doc.site_name) and control.remote_people_enabled(
			client_doc.site_name
		):
			scheduled.append(name)
		elif not sync_client(name):
			unreachable.append(name)
	return {"unreachable": unreachable, "scheduled": scheduled}


def sync_client(name: str) -> bool:
	"""Make a client's Vest Client User rows match its workspace. False if it couldn't be read."""
	client = frappe.get_doc("Vest Client", name)
	if control.remote_digest(client.site_name):
		# The workspace publishes this data through its scheduled connector.
		return False
	with filelock(f"vest_people_{frappe.scrub(name)}"):
		users = control.read_workspace_users(client)
		if users is None:
			return False
		replace_people(name, users)
	return True


def replace_people(name, users):
	rows = {
		row.email: row for row in frappe.get_all("Vest Client User", filters={"client": name}, fields=FIELDS)
	}
	for user in users:
		values = {
			"full_name": user.full_name or user.email,
			"enabled_in_workspace": 1 if user.enabled else 0,
			"last_login": user.last_login,
			"last_active": user.get("last_active"),
		}
		row = rows.pop(user.email, None)
		if not row:
			frappe.get_doc(
				{"doctype": "Vest Client User", "client": name, "email": user.email, **values}
			).insert(ignore_permissions=True)
			continue
		changed = {key: value for key, value in values.items() if row.get(key) != value}
		if changed:
			frappe.db.set_value("Vest Client User", row.name, changed, update_modified=False)
	# Whoever is left was deleted from the workspace.
	for row in rows.values():
		frappe.delete_doc("Vest Client User", row.name, ignore_permissions=True, force=True)


def _ready_clients() -> list[str]:
	return [
		client.name
		for client in frappe.get_all("Vest Client", fields=["name", "workspace_status"])
		if client.workspace_status not in control.PENDING_WORKSPACE
	]
