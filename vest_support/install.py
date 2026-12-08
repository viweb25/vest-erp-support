"""Initialize Vest Support on a designated control site."""

import frappe

from vest_support import control, support


def prepare_install():
	control.require_control_site()


def initialize():
	if not control.is_control_site():
		return
	# Page import uses timestamps, so force the metadata update for an existing control DB.
	if frappe.db.get_value("Page", "vest-support", "module") == "vest ERP":
		frappe.reload_doc("vest_support", "page", "vest_support", force=True)
	control.sync_catalogue()
	support.set_home_page()
