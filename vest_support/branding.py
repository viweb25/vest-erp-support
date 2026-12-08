"""Support navigation exposed through the shared Vest Desk shell."""

import frappe

HOME = "vest-support"


def control_branding():
	return {
		"title": "Vest Support",
		"logo": "/assets/vest_support/images/vest-support.svg",
		"route": f"/desk/{HOME}",
		"description": frappe._("Clients, their apps, payments and users"),
		"navigation": {
			"name": HOME,
			"label": frappe._("Vest Support"),
			"icon": "headset",
			"links": [
				{"type": "link", "label": "Dashboard", "icon": "layout-dashboard", "href": f"/desk/{HOME}"},
				{
					"type": "link",
					"label": "Clients",
					"icon": "building-2",
					"href": f"/desk/{HOME}/vest-client",
				},
				{
					"type": "link",
					"label": "Client users",
					"icon": "user-check",
					"href": f"/desk/{HOME}/vest-client-user",
				},
			],
		},
	}
