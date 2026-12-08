"""Tenant-scoped API used by independently deployed Vest Apps workspaces."""

import hashlib
import hmac
from datetime import datetime

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import now_datetime

from company_erp.support_connector import KEY_PATTERN, PROTOCOL, REVISION_PATTERN, policy_revision
from company_erp.workspaces import SITE_NAME
from vest_support import control, people


def _authorized_client(*, lock=False):
	site = frappe.get_request_header("X-Vest-Workspace", "")
	key = frappe.get_request_header("X-Vest-Sync-Key", "")
	if (
		not control.is_control_site()
		or len(site) > 253
		or not SITE_NAME.fullmatch(site)
		or not KEY_PATTERN.fullmatch(key)
	):
		raise frappe.AuthenticationError("Invalid Vest workspace connector credentials")
	expected = control.remote_digest(site, fresh=True)
	actual = hashlib.sha256(key.encode()).hexdigest()
	if not expected or not hmac.compare_digest(expected, actual):
		raise frappe.AuthenticationError("Invalid Vest workspace connector credentials")
	name = frappe.db.get_value("Vest Client", {"site_name": site}, "name", for_update=lock)
	if not name:
		raise frappe.PermissionError("Vest workspace is not registered")
	client = frappe.get_doc("Vest Client", name)
	if client.workspace_status in control.PENDING_WORKSPACE:
		raise frappe.PermissionError("Vest workspace setup is pending")
	return client


def _policy(client):
	return {**control.build_entitlement(client), "client_id": client.name}


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=120, seconds=60, methods=["GET"])
def snapshot():
	client = _authorized_client()
	policy = _policy(client)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return {
		"protocol": PROTOCOL,
		"workspace": client.site_name,
		"revision": policy_revision(policy),
		"policy": policy,
	}


def _parse_people(data):
	if not isinstance(data, dict) or not isinstance(data.get("users"), list) or len(data["users"]) > 10000:
		raise frappe.ValidationError("Invalid Vest workspace people snapshot")
	zone = data.get("timezone")
	if not isinstance(zone, str) or len(zone) > 64:
		raise frappe.ValidationError("Invalid Vest workspace timezone")
	rows = []
	emails = set()
	for row in data["users"]:
		if not isinstance(row, dict):
			raise frappe.ValidationError("Invalid Vest workspace user")
		email = row.get("email")
		name = row.get("full_name")
		enabled = row.get("enabled")
		if (
			not isinstance(email, str)
			or len(email) > 140
			or "@" not in email
			or email.lower() in emails
			or not isinstance(name, (str, type(None)))
			or len(name or "") > 140
			or enabled not in (0, 1)
		):
			raise frappe.ValidationError("Invalid Vest workspace user")
		emails.add(email.lower())
		values = {}
		for field in ("last_login", "last_active"):
			moment = row.get(field)
			try:
				parsed = datetime.fromisoformat(moment) if moment else None
				if parsed and parsed.tzinfo is not None:
					raise ValueError
				values[field] = control.in_support_time(parsed, zone)
			except (TypeError, ValueError, OverflowError) as exc:
				raise frappe.ValidationError("Invalid Vest workspace activity time") from exc
		rows.append(frappe._dict(email=email, full_name=name, enabled=enabled, **values))
	return rows


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=120, seconds=60, methods=["POST"])
def acknowledge(revision: str, people_snapshot: dict | None = None):
	client = _authorized_client(lock=True)
	policy = _policy(client)
	if not REVISION_PATTERN.fullmatch(revision) or not hmac.compare_digest(revision, policy_revision(policy)):
		frappe.local.response["http_status_code"] = 409
		return {"applied": False}
	if people_snapshot is not None and control.remote_people_enabled(client.site_name):
		people.replace_people(client.name, _parse_people(people_snapshot))
	if client.applied_policy_revision != revision or not (client.sync_status or "").startswith(_("Applied")):
		frappe.db.set_value(
			"Vest Client",
			client.name,
			{
				"sync_status": _("Applied {0}").format(now_datetime().strftime("%Y-%m-%d %H:%M")),
				"applied_policy_revision": revision,
				**control.access_summary(policy),
			},
			update_modified=False,
		)
	return {"applied": True, "revision": revision}
