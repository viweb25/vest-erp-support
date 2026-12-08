import frappe
from frappe import _
from frappe.model.document import Document

from vest_support import control


class VestPlan(Document):
	def validate(self):
		control.require_control_site()
		seen = set()
		rows = []
		for row in self.items:
			if row.item not in seen:
				seen.add(row.item)
				rows.append(row)
		self.items = rows

		if self.is_trial_plan:
			other = frappe.db.get_value(
				"Vest Plan", {"is_trial_plan": 1, "name": ("!=", self.name or "")}, "name"
			)
			if other:
				frappe.throw(_("Plan {0} is already used for new sign-ups.").format(other))

	def on_update(self):
		control.push_clients({"plan": self.name})
