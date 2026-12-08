app_name = "vest_support"
app_title = "Vest Support"
app_publisher = "Vest"
app_description = "Subscription and workspace management for Vest"
app_email = "admin@viwebsync.com"
app_license = "MIT"
required_apps = ["company_erp", "erpnext", "hrms", "crm"]

app_include_css = ["vest_support.bundle.css"]
app_include_js = ["vest_support.bundle.js"]
before_install = "vest_support.install.prepare_install"
after_install = "vest_support.install.initialize"
after_migrate = "vest_support.install.initialize"
before_request = [
	"vest_support.onboarding.check_entry_request",
	"vest_support.control.check_control_request",
]
vest_control_branding = "vest_support.branding.control_branding"
vest_entry_context = "vest_support.onboarding.get_entry_context"
scheduler_events = {
	"cron": {
		"*/5 * * * *": [
			"vest_support.control.retry_pending_access",
			"vest_support.people.sync_all",
		]
	},
}
