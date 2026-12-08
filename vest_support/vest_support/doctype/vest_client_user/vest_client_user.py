import frappe
from frappe import _
from frappe.model.document import Document

from vest_support import control


class VestClientUser(Document):
	"""A person in a client's workspace, read from it (people.py). Vest staff only look."""

	def validate(self):
		control.require_control_site()
		before = self.get_doc_before_save()
		if before and (before.client != self.client or before.email != self.email):
			frappe.throw(_("A person's client and email come from their workspace and can't be changed."))
