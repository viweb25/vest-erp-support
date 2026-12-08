// Vest Support: the dashboard Vest staff open first on the control site. Drawn by
// vest_support.bundle.js (vest.support), with its data from vest_support.support.get_dashboard.

frappe.pages["vest-support"].on_page_load = (wrapper) => vest.support.mount(wrapper);
frappe.pages["vest-support"].on_page_show = (wrapper) => vest.support.show(wrapper);
