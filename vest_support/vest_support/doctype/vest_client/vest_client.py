import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from vest_support import control


class VestClient(Document):
	def validate(self):
		control.require_control_site()
		self.client_name = (self.client_name or "").strip()
		self.site_name = (self.site_name or "").strip().lower()
		if not control.SITE_NAME.fullmatch(self.site_name) or self.site_name == frappe.local.site:
			frappe.throw(_("Enter the client's own site name, for example acme.vest.com."))
		previous = self.get_doc_before_save()
		if (
			previous
			and previous.site_name != self.site_name
			and (
				previous.workspace_status
				or control.remote_digest(previous.site_name)
				or control.client_site_config_path(previous.site_name)
			)
		):
			frappe.throw(_("The site of a registered workspace cannot be changed."))
		if self.grace_days < 0:
			frappe.throw(_("Grace days must be zero or higher."))

		if self.has_value_changed("plan") and frappe.db.get_value("Vest Plan", self.plan, "disabled"):
			frappe.throw(_("Plan {0} is disabled.").format(self.plan))

		self._clean_overrides()

		# A recorded payment moves Paid until forward, never back.
		covered = [getdate(row.covers_until) for row in self.payments if row.covers_until]
		if covered and (not self.paid_until or max(covered) > getdate(self.paid_until)):
			self.paid_until = max(covered)

		self.update(control.access_summary(control.build_entitlement(self)))

	def _clean_overrides(self):
		"""Keep one row per item, and only rows that really change the plan."""
		in_plan = set(frappe.get_all("Vest Plan Item", filters={"parent": self.plan}, pluck="item"))
		rows = {}
		for row in self.overrides:
			rows[row.item] = row  # the last row for an item wins
		self.overrides = [row for item, row in rows.items() if bool(row.allow) != (item in in_plan)]

	def on_update(self):
		control.queue_push(self)

	def on_trash(self):
		control.require_control_site()
		if (
			self.workspace_status
			or control.remote_digest(self.site_name)
			or control.client_site_config_path(self.site_name)
		):
			frappe.throw(_("Set the subscription to Cancelled to close access to this workspace."))
