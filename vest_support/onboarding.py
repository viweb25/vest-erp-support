"""Public entry point for independent Vest workspaces."""

import hashlib
import os
import re
import secrets
from html import escape
from urllib.parse import urlencode, urlsplit

import frappe
from frappe import _
from frappe.geo.country_info import get_all as get_countries
from frappe.rate_limiter import rate_limit
from frappe.utils import add_days, today, validate_email_address
from frappe.utils.synchronization import filelock
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

from company_erp.workspaces import SITE_NAME, entry_origin, is_control_site
from vest_support.control import client_site_config_path, remote_digest, same_bench_enabled

WORKSPACE_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
RESERVED = {"admin", "app", "assets", "mail", "support", "vest", "www"}
PENDING_STATES = {"Pending", "Provisioning", "Failed"}


def workspace_site(workspace):
	domain = str(frappe.conf.get("vest_workspace_domain") or "").lower()
	label = workspace.strip().lower()
	if not WORKSPACE_NAME.fullmatch(label) or label in RESERVED or not SITE_NAME.fullmatch(domain):
		frappe.throw(_("Use 3 to 40 letters, numbers or hyphens for your workspace ID."))
	return f"{label}.{domain}"


def workspace_origin(site):
	entry = urlsplit(entry_origin() or "")
	port = f":{entry.port}" if entry.port is not None else ""
	return f"{entry.scheme or 'https'}://{site}{port}"


def public_entry():
	origin = entry_origin()
	return is_control_site() and origin and frappe.request.host.lower() == urlsplit(origin).netloc.lower()


def get_entry_context():
	if not public_entry():
		return {}
	return {"api": "/api/method/vest_support.onboarding.", "signup": signup_available()}


def check_entry_request():
	if not public_entry():
		return
	path = frappe.request.path
	if frappe.form_dict.get("cmd") or frappe.get_request_header("Authorization"):
		frappe.throw(_("Open Vest to continue."), frappe.PermissionError)
	if path == "/vest":
		return
	for method in ("find_workspace", "request_workspace", "confirm_workspace"):
		if path == f"/api/method/vest_support.onboarding.{method}":
			return
	if frappe.request.method in ("GET", "HEAD") and not path.startswith("/api/"):
		# Any other page of the entry address (/, /login, /desk...) leads to the sign-in page.
		# A request hook can't return a response, but Frappe sends a raised HTTPException's own.
		raise HTTPException(response=redirect("/vest", 302))
	frappe.throw(_("Open Vest to continue."), frappe.PermissionError)


def signup_plan():
	return frappe.db.get_value("Vest Plan", {"is_trial_plan": 1, "disabled": 0}, "name")


def signup_available():
	return bool(
		same_bench_enabled()
		and frappe.conf.get("vest_workspace_domain")
		and signup_plan()
		and _can_send_email()
	)


def _can_send_email():
	# Sign-up depends on its emails, so without outgoing mail it isn't offered at all.
	from frappe.email.doctype.email_account.email_account import EmailAccount

	return bool(EmailAccount.find_default_outgoing())


def _require_entry():
	if not public_entry():
		frappe.throw(_("Open the Vest sign-in address to continue."), frappe.PermissionError)
	# Browser requests must originate on this entry page, even when the session is Guest.
	if frappe.get_request_header("Origin") != entry_origin():
		frappe.throw(_("Open the Vest sign-in address to continue."), frappe.PermissionError)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=3600)
def find_workspace(workspace: str):
	_require_entry()
	workspace = workspace.strip().lower()
	domain = str(frappe.conf.get("vest_workspace_domain") or "").lower()
	site = workspace if "." in workspace or not domain else f"{workspace}.{domain}"
	if not SITE_NAME.fullmatch(site):
		frappe.throw(_("Enter a valid workspace ID or address."))
	client = frappe.db.get_value("Vest Client", {"site_name": site}, ["workspace_status"], as_dict=True)
	if not client:
		frappe.throw(_("Workspace unavailable. Check the address or contact your workspace owner."))
	if client.workspace_status in PENDING_STATES:
		frappe.throw(_("This workspace is being set up. Use the link in your welcome email when it arrives."))
	if not remote_digest(site) and not client_site_config_path(site):
		frappe.throw(_("Workspace unavailable. Check the address or contact your workspace owner."))
	return {"url": workspace_origin(site) + "/login?" + urlencode({"redirect-to": "/vest"})}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=8, seconds=3600)
def request_workspace(company: str, workspace: str, owner: str, email: str, country: str, timezone: str):
	_require_entry()
	if not signup_available():
		frappe.throw(_("Workspace sign-up is currently unavailable."))
	company, owner, email = company.strip(), owner.strip(), email.strip().lower()
	if not company or not owner or len(company) > 100 or len(owner) > 100:
		frappe.throw(_("Enter your company name and your name, up to 100 characters each."))
	if len(email) > 140 or validate_email_address(email) != email or " " in email or "," in email:
		frappe.throw(_("Enter one valid work email address."))
	country_info = get_countries().get(country, {})
	if not country_info.get("currency") or timezone not in country_info.get("timezones", []):
		frappe.throw(_("Choose a country and one of its time zones."))
	site = workspace_site(workspace)
	if frappe.db.exists("Vest Client", {"site_name": site}) or os.path.lexists(
		frappe.get_site_path("..", site)
	):
		frappe.throw(_("This workspace ID is already in use."))
	token = secrets.token_urlsafe(32)
	frappe.cache.set_value(
		_token_key(token),
		{
			"client_name": company,
			"site_name": site,
			"contact_email": email,
			"workspace_owner": owner,
			"workspace_country": country,
			"workspace_timezone": timezone,
		},
		expires_in_sec=1800,
	)
	link = f"{entry_origin()}/vest#verify={token}"
	frappe.sendmail(
		recipients=[email],
		subject=_("Verify your Vest workspace email"),
		message=_("Confirm your email to create your Vest workspace.")
		+ f'<p><a href="{escape(link)}">Verify email</a></p>',
		# The person is waiting for it; the queue would send it at the next scheduler run.
		now=True,
	)


def _token_key(token):
	return "vest_signup:" + hashlib.sha256(token.encode()).hexdigest()


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=12, seconds=3600)
def confirm_workspace(token: str):
	_require_entry()
	if not TOKEN_PATTERN.fullmatch(token):
		frappe.throw(_("This confirmation link is invalid or expired."))
	key = _token_key(token)
	with filelock("vest_confirm_signup"):
		details = frappe.cache.get_value(key, use_local_cache=False)
		if not details:
			frappe.throw(_("This confirmation link is invalid or expired."))
		plan = signup_plan()
		if not plan:
			frappe.throw(_("Workspace sign-up is currently unavailable."))
		site = details["site_name"]
		# A duplicate submission of the same verified signup may follow a committed request.
		if frappe.db.exists("Vest Client", {"site_name": site}):
			frappe.throw(_("This workspace ID is already in use."))
		doc = frappe.get_doc(
			{
				"doctype": "Vest Client",
				**details,
				"plan": plan,
				"status": "Trial",
				"paid_until": add_days(today(), 14),
				"grace_days": 0,
				"workspace_status": "Pending",
				"provisioning_id": secrets.token_hex(12),
			}
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		frappe.cache.delete_value(key)
