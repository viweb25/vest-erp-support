// Vest Support (the control site): its dashboard, and the permission checkbox tree used on Plans
// and Clients.
//
// The tree is apps > modules > sections > menu items, each with a checkbox, for the four client
// apps: Vest ERP, Vest CRM, Vest HR and Vest Admin. Module and app checkboxes tick everything below
// them. On a client, items that differ from the plan are marked.

frappe.provide("vest");

vest.get_permission_tree = (() => {
	let cached;
	return () => {
		cached =
			cached ||
			frappe
				.xcall("vest_support.control.get_permission_tree")
				.catch((e) => ((cached = null), Promise.reject(e)));
		return cached;
	};
})();

vest.PermissionTree = class PermissionTree {
	// wrapper: element; tree: from get_permission_tree; checked: Set of item names;
	// base: Set of plan item names (clients only); read_only; on_change(Set)
	constructor({ wrapper, tree, checked, base = null, read_only = false, on_change }) {
		Object.assign(this, { tree, checked: new Set(checked), base, read_only, on_change });
		this.wrapper = wrapper;
		this.open = new Set();
		this.query = "";
		if (base) {
			// On a client, open the modules where it differs from its plan.
			for (const app of tree) {
				for (const mod of app.modules) {
					const differs = this.items_of(mod).some(
						(i) => this.checked.has(i.name) !== base.has(i.name)
					);
					if (differs) this.open.add(`${app.app}::${mod.module}`);
				}
			}
		}
		this.render();
	}

	items_of(node) {
		if (node.items) return node.items;
		if (node.sections) return node.sections.flatMap((s) => s.items);
		return node.modules.flatMap((m) => this.items_of(m));
	}

	state(node) {
		const items = this.items_of(node);
		const on = items.filter((i) => this.checked.has(i.name)).length;
		return {
			on,
			total: items.length,
			all: on === items.length,
			some: on > 0 && on < items.length,
		};
	}

	matches(item) {
		return !this.query || item.label.toLowerCase().includes(this.query);
	}

	set(items, value) {
		for (const item of items) {
			if (value) this.checked.add(item.name);
			else this.checked.delete(item.name);
		}
		this.on_change && this.on_change(new Set(this.checked));
		this.render();
	}

	render() {
		const esc = frappe.utils.escape_html;
		const total = this.tree.flatMap((a) => this.items_of(a)).length;
		const checkbox = (key, st, label) =>
			`<input type="checkbox" aria-label="${esc(label)}" data-key="${esc(key)}" ${
				st.all ? "checked" : ""
			} ${this.read_only ? "disabled" : ""} ${st.some ? 'data-some="1"' : ""}>`;

		const item_html = (item) => {
			const on = this.checked.has(item.name);
			let badge = "";
			if (this.base) {
				const in_plan = this.base.has(item.name);
				if (on && !in_plan)
					badge = `<span class="vest-pt__badge is-added">${__("Added")}</span>`;
				if (!on && in_plan)
					badge = `<span class="vest-pt__badge is-removed">${__("Removed")}</span>`;
			}
			const kind =
				item.link_type !== "DocType" ? `<small>${__(item.link_type)}</small>` : "";
			return `<label class="vest-pt__item ${on ? "is-on" : ""}">
				<input type="checkbox" data-item="${esc(item.name)}" ${on ? "checked" : ""} ${
				this.read_only ? "disabled" : ""
			}>
				<span>${esc(item.label)}</span>${kind}${badge}
			</label>`;
		};

		const module_html = (app, mod) => {
			const key = `${app.app}::${mod.module}`;
			const sections = mod.sections
				.map((s) => ({ ...s, items: s.items.filter((i) => this.matches(i)) }))
				.filter((s) => s.items.length);
			if (!sections.length) return "";
			const st = this.state(mod);
			const is_open = this.query || this.open.has(key);
			return `<div class="vest-pt__module ${is_open ? "is-open" : ""}">
				<div class="vest-pt__head">
					${checkbox(key, st, __(mod.label || mod.module))}
					<button type="button" class="vest-pt__toggle" data-toggle="${esc(key)}" aria-expanded="${Boolean(
				is_open
			)}">
						<span>${esc(__(mod.label || mod.module))}</span>
						<span class="vest-pt__count">${st.on} / ${st.total}</span>
					</button>
				</div>
				<div class="vest-pt__body">${sections
					.map(
						(s) => `<div class="vest-pt__section">
							${s.label ? `<div class="vest-pt__section-label">${esc(__(s.label))}</div>` : ""}
							<div class="vest-pt__items">${s.items.map(item_html).join("")}</div>
						</div>`
					)
					.join("")}</div>
			</div>`;
		};

		const apps_html = this.tree
			.map((app) => {
				const modules = app.modules.map((m) => module_html(app, m)).join("");
				if (!modules) return "";
				const st = this.state(app);
				return `<section class="vest-pt__app">
					<div class="vest-pt__app-head">
						${checkbox(app.app, st, app.title)}
						<strong>${esc(app.title)}</strong>
						<span class="vest-pt__count">${st.on} / ${st.total}</span>
					</div>
					${app.note ? `<p class="vest-pt__note">${esc(app.note)}</p>` : ""}
					${modules}
				</section>`;
			})
			.join("");

		this.wrapper.innerHTML = `<div class="vest-pt">
			<div class="vest-pt__bar">
				<input type="search" class="form-control vest-pt__search" placeholder="${__(
					"Search menu items"
				)}" value="${esc(this.query)}">
				<button type="button" class="btn btn-default btn-xs" data-action="expand">${__(
					"Expand all"
				)}</button>
				<button type="button" class="btn btn-default btn-xs" data-action="collapse">${__(
					"Collapse all"
				)}</button>
				<span class="vest-pt__total">${__("{0} of {1} ticked", [this.checked.size, total])}</span>
			</div>
			${apps_html || `<p class="text-muted">${__("No menu items match.")}</p>`}
		</div>`;

		this.wrapper
			.querySelectorAll("input[data-some]")
			.forEach((el) => (el.indeterminate = true));
		this.bind();
	}

	find(key) {
		for (const app of this.tree) {
			if (app.app === key) return app;
			for (const mod of app.modules) if (`${app.app}::${mod.module}` === key) return mod;
		}
	}

	bind() {
		const root = this.wrapper;
		const search = root.querySelector(".vest-pt__search");
		search.addEventListener(
			"input",
			frappe.utils.debounce(() => {
				this.query = search.value.trim().toLowerCase();
				this.render();
				const again = this.wrapper.querySelector(".vest-pt__search");
				again.focus();
				again.setSelectionRange(again.value.length, again.value.length);
			}, 250)
		);
		root.querySelectorAll("[data-toggle]").forEach((el) =>
			el.addEventListener("click", () => {
				const key = el.dataset.toggle;
				this.open.has(key) ? this.open.delete(key) : this.open.add(key);
				this.render();
			})
		);
		root.querySelector('[data-action="expand"]').addEventListener("click", () => {
			this.tree.forEach((a) =>
				a.modules.forEach((m) => this.open.add(`${a.app}::${m.module}`))
			);
			this.render();
		});
		root.querySelector('[data-action="collapse"]').addEventListener("click", () => {
			this.open.clear();
			this.render();
		});
		if (this.read_only) return;
		root.querySelectorAll("input[data-key]").forEach((el) =>
			el.addEventListener("change", () =>
				this.set(this.items_of(this.find(el.dataset.key)), el.checked)
			)
		);
		root.querySelectorAll("input[data-item]").forEach((el) =>
			el.addEventListener("change", () => this.set([{ name: el.dataset.item }], el.checked))
		);
	}
};

// ---------------------------------------------------------------------------------------------
// Forms
// ---------------------------------------------------------------------------------------------

frappe.ui.form.on("Vest Plan", {
	async refresh(frm) {
		const tree = await vest.get_permission_tree();
		new vest.PermissionTree({
			wrapper: frm.fields_dict.permissions_html.$wrapper.get(0),
			tree,
			checked: new Set((frm.doc.items || []).map((r) => r.item)),
			read_only: !frm.perm[0]?.write,
			on_change(checked) {
				frm.clear_table("items");
				for (const item of checked) frm.add_child("items", { item });
				frm.dirty();
			},
		});
	},
});

frappe.ui.form.on("Vest Client", {
	refresh(frm) {
		vest.render_client_tree(frm).then(() => {
			if (vest.show_access_of !== frm.doc.name) return;
			vest.show_access_of = null;
			frm.scroll_to_field("permissions_html");
		});
		if (
			!frm.is_new() &&
			!["Pending", "Provisioning", "Failed"].includes(frm.doc.workspace_status)
		) {
			frm.add_custom_button(__("Users"), () => vest.open_people(frm.doc.name));
		}
	},
	plan(frm) {
		vest.render_client_tree(frm);
	},
});

vest.render_client_tree = async (frm) => {
	const wrapper = frm.fields_dict.permissions_html.$wrapper.get(0);
	const plan_name = frm.doc.plan;
	const client_name = frm.doc.name;
	if (!frm.doc.plan) {
		wrapper.innerHTML = `<p class="text-muted">${__(
			"Choose a plan to see its permissions."
		)}</p>`;
		return;
	}
	const [tree, plan] = await Promise.all([
		vest.get_permission_tree(),
		frappe.db.get_doc("Vest Plan", plan_name),
	]);
	if (frm.doc.plan !== plan_name || frm.doc.name !== client_name || !wrapper.isConnected) return;
	const base = new Set((plan.items || []).map((r) => r.item));
	const checked = new Set(base);
	for (const row of frm.doc.overrides || []) {
		if (row.allow) checked.add(row.item);
		else checked.delete(row.item);
	}
	new vest.PermissionTree({
		wrapper,
		tree,
		checked,
		base,
		read_only: !frm.perm[0]?.write,
		on_change(now) {
			const prices = Object.fromEntries(
				(frm.doc.overrides || []).map((r) => [r.item, r.price])
			);
			frm.clear_table("overrides");
			for (const item of now) {
				if (!base.has(item))
					frm.add_child("overrides", { item, allow: 1, price: prices[item] });
			}
			for (const item of base) {
				if (!now.has(item)) frm.add_child("overrides", { item, allow: 0 });
			}
			frm.dirty();
		},
	});
};

// People in client workspaces (Vest Client User): read from the workspaces every five minutes,
// or now with the refresh buttons. Vest staff see who uses the apps; access is per client.
vest.refresh_people = async (client) => {
	const { unreachable, scheduled } = await frappe.xcall(
		"vest_support.people.refresh",
		client ? { client } : {},
		"POST"
	);
	if (scheduled.length) {
		frappe.show_alert({
			message: __("These workspaces send user activity on their next sync."),
			indicator: "blue",
		});
	}
	if (unreachable.length) {
		frappe.show_alert({
			message: __("Could not read the workspace of {0}.", [unreachable.join(", ")]),
			indicator: "orange",
		});
	}
};

vest.open_people = async (client) => {
	frappe.show_alert({ message: __("Reading the workspace's users…"), indicator: "blue" }, 3);
	try {
		await vest.refresh_people(client);
	} finally {
		frappe.set_route("List", "Vest Client User", { client });
	}
};

frappe.listview_settings["Vest Client User"] = {
	hide_name_column: true,
	get_indicator(doc) {
		if (!doc.enabled_in_workspace)
			return [__("Disabled in workspace"), "gray", "enabled_in_workspace,=,0"];
		return [__("Can sign in"), "green", "enabled_in_workspace,=,1"];
	},
	add_fields: ["enabled_in_workspace"],
	onload(listview) {
		listview.page.add_inner_button(__("Refresh from workspaces"), async () => {
			await vest.refresh_people(listview.filters.find((f) => f[1] === "client")?.[3]);
			listview.refresh();
		});
	},
};

// A person's record comes from their workspace: nothing to save, even for Administrator.
frappe.ui.form.on("Vest Client User", {
	refresh(frm) {
		frm.disable_save();
	},
});

// ---------------------------------------------------------------------------------------------
// Vest Support: the dashboard (page "vest-support", the desk's home on the control site)
// ---------------------------------------------------------------------------------------------

// Open a client on its permission tree: which apps, modules and menu items it can use.
vest.open_access = (client) => {
	vest.show_access_of = client;
	frappe.set_route("Form", "Vest Client", client);
};

vest.support = (() => {
	const TONES = ["orange", "blue", "green", "purple", "pink", "teal", "yellow"];
	const CLIENT = "/desk/vest-support/vest-client";
	const state = { root: null, data: null, loaded_at: 0, query: "", app: null };

	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
	// An icon from the desk's sprite, or a plain one when this Frappe version lacks it.
	const icon = (name, size = "sm") => {
		const html = frappe.utils.icon(name, size);
		const ref = /href="#([^"]+)"/.exec(html);
		return ref && document.getElementById("icon-dot") && !document.getElementById(ref[1])
			? frappe.utils.icon("file", size)
			: html;
	};
	const tone_of = (text) => {
		let hash = 0;
		for (const char of String(text || "")) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
		return TONES[hash % TONES.length];
	};
	const initials = (text) => frappe.get_abbr(String(text || "?"), 2);
	const money = (value) => format_currency(value || 0, state.data?.currency, 0);
	const number = (value) => format_number(value || 0, null, 0);
	const date = (value) => (value ? frappe.datetime.str_to_user(value) : "");
	const client_href = (name) => `${CLIENT}/${encodeURIComponent(name)}`;
	const reduce_motion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

	function days_text(days) {
		if (days == null) return __("No end date");
		if (days === 0) return __("Ends today");
		if (days === 1) return __("Ends tomorrow");
		if (days === -1) return __("Ended yesterday");
		return days > 0 ? __("{0} days left", [days]) : __("Ended {0} days ago", [-days]);
	}

	function mount(wrapper) {
		const page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Vest Support"),
			single_column: true,
		});
		state.root = document.createElement("div");
		state.root.className = "vx-home vx-support is-loading";
		state.root.innerHTML = `<div class="vx-skeleton"><i></i><i></i><i></i><i></i></div>`;
		page.main.get(0).appendChild(state.root);
		bind(state.root);
		load();
	}

	// Fresh figures when the dashboard is opened again after a minute.
	function show() {
		if (state.root && Date.now() - state.loaded_at > 60000) load();
	}

	function load() {
		state.loaded_at = Date.now();
		return frappe
			.xcall("vest_support.support.get_dashboard")
			.then((data) => {
				state.data = data;
				render();
			})
			.catch(() => {
				state.root.classList.remove("is-loading");
				state.root.innerHTML = `<p class="vx-card vx-empty">${esc(
					__("Could not load Vest Support. Please reload.")
				)}</p>`;
			});
	}

	// ---- pieces ---------------------------------------------------------------------------

	function kpi_html(k, i) {
		const value = k.kind === "currency" ? money(k.value) : number(k.value);
		return `<button type="button" class="vx-kpi vx-tone--${esc(k.tone)}" data-kpi="${esc(
			k.key
		)}" style="--i:${i}">
			<span class="vx-kpi__label">${esc(k.label)}</span>
			<span class="vx-kpi__value" data-count="${esc(k.value)}" data-kind="${esc(k.kind)}">${esc(
			value
		)}</span>
			${k.sub ? `<span class="vx-kpi__hint">${esc(k.sub)}</span>` : ""}
			<span class="vx-kpi__icon">${icon(k.icon, "lg")}</span>
		</button>`;
	}

	function app_html(a, i) {
		const info = state.data.app_info[a.app];
		const share = a.live ? Math.round((a.clients / a.live) * 100) : 0;
		const on = state.app === a.app;
		return `<button type="button" class="vx-sapp vx-tone--${esc(info.tone)} ${
			on ? "is-on" : ""
		}" data-app="${esc(a.app)}" aria-pressed="${on}" style="--i:${i}">
			<span class="vx-sapp__head">
				<span class="vx-sapp__logo"><img src="${esc(info.logo)}" alt=""></span>
				<span class="vx-sapp__text"><strong>${esc(info.title)}</strong><small>${esc(
			__("{0} modules · {1} menu items", [a.modules, a.items])
		)}</small></span>
			</span>
			<span class="vx-sapp__count"><b data-count="${esc(a.clients)}" data-kind="number">${esc(
			number(a.clients)
		)}</b><small>${esc(__("of {0} live clients use it", [a.live]))}</small></span>
			<span class="vx-sapp__bar"><i style="--w:${share}%"></i></span>
			<span class="vx-sapp__go">${esc(on ? __("Showing its clients") : __("Show its clients"))}${icon(
			on ? "x" : "arrow-down",
			"xs"
		)}</span>
		</button>`;
	}

	function app_chips(apps) {
		return state.data.app_info
			? Object.entries(state.data.app_info)
					.map(([app, info]) => {
						const row = apps.find((a) => a.app === app);
						const on = row && (row.on === undefined || row.on > 0);
						const tip = !row?.total
							? on
								? info.title
								: __("{0}: not included", [info.title])
							: on
							? __("{0}: {1} of {2} modules, {3} of {4} menu items", [
									info.title,
									row.modules,
									row.all_modules,
									row.on,
									row.total,
							  ])
							: __("{0}: not included", [info.title]);
						return `<span class="vx-capp ${
							on ? `is-on vx-tone--${esc(info.tone)}` : "is-off"
						}" title="${esc(tip)}">${esc(info.short)}</span>`;
					})
					.join("")
			: "";
	}

	function client_row(c, i) {
		const paid = c.paid_until
			? `<strong>${esc(date(c.paid_until))}</strong><small class="${
					c.days_left != null && c.days_left < 0 ? "is-red" : ""
			  }">${esc(days_text(c.days_left))}</small>`
			: `<strong>—</strong><small>${esc(days_text(null))}</small>`;
		return `<div class="vx-crow" role="row" style="--i:${i}">
			<a class="vx-crow__client" role="cell" href="${client_href(c.name)}">
				<span class="vx-ava vx-tone--${tone_of(c.title)}">${esc(initials(c.title))}</span>
				<span class="vx-rows__main"><strong>${esc(c.title)}</strong><small>${esc(c.site)}</small></span>
			</a>
			<span class="vx-crow__cell" role="cell"><strong>${esc(c.plan || "—")}</strong><small>${esc(
			c.monthly ? __("{0} a month", [money(c.monthly)]) : __("Free")
		)}</small></span>
			<span class="vx-crow__apps" role="cell">${app_chips(c.apps)}</span>
			<span class="vx-crow__cell" role="cell"><span class="vx-badge vx-tone--${esc(
				c.tone
			)}"><i></i>${esc(c.state)}</span></span>
			<span class="vx-crow__cell" role="cell">${paid}</span>
			<span class="vx-crow__cell" role="cell"><strong>${esc(number(c.people))}</strong><small>${esc(
			c.active_today
				? __("{0} active today", [c.active_today])
				: c.people === 1
				? __("user")
				: __("users")
		)}</small></span>
			<span class="vx-crow__actions" role="cell">
				<button type="button" class="vx-iconbtn" data-access="${esc(c.name)}" title="${esc(
			__("What this client can use")
		)}" aria-label="${esc(__("Access of {0}", [c.title]))}">${icon("shield-check")}</button>
				<button type="button" class="vx-iconbtn" data-people="${esc(c.name)}" title="${esc(
			__("Users of this workspace")
		)}" aria-label="${esc(__("Users of {0}", [c.title]))}">${icon("users")}</button>
				${
					c.url
						? `<a class="vx-iconbtn" href="${esc(
								c.url
						  )}" target="_blank" rel="noopener" title="${esc(
								__("Open the workspace")
						  )}" aria-label="${esc(
								__("Open the workspace of {0}", [c.title])
						  )}">${icon("external-link")}</a>`
						: ""
				}
			</span>
		</div>`;
	}

	function visible_clients() {
		const query = state.query.toLowerCase();
		return state.data.clients.filter(
			(c) =>
				(!state.app || c.apps.some((a) => a.app === state.app && a.on > 0)) &&
				(!query ||
					[c.title, c.site, c.plan, c.state, c.owner]
						.join(" ")
						.toLowerCase()
						.includes(query))
		);
	}

	function table_html() {
		const rows = visible_clients();
		if (!rows.length) {
			return `<p class="vx-empty">${icon("search", "lg")}<span>${esc(
				state.data.clients.length ? __("No client matches.") : __("No clients yet.")
			)}</span></p>`;
		}
		return rows.map(client_row).join("");
	}

	function attention_html(items) {
		const shown = items.slice(0, 6);
		return `<section class="vx-attention ${items.length ? "" : "is-calm"}">
			<span class="vx-attention__bell">${icon(items.length ? "bell-ring" : "circle-check", "lg")}</span>
			<div>
				<h2>${esc(items.length ? __("Needs attention") : __("All clear"))}</h2>
				<p>${esc(
					items.length
						? __("{0} things to look at across your clients.", [items.length])
						: __("Every client is paid up and has its access applied.")
				)}</p>
				<ul>${shown
					.map(
						(a) =>
							`<li><a href="${client_href(a.client)}">${icon(
								a.icon,
								"xs"
							)}<span>${esc(a.text)}</span><b>${esc(a.title)}</b></a></li>`
					)
					.join("")}</ul>
			</div>
		</section>`;
	}

	function payments_html(payments) {
		const rows = payments.map(
			(p) => `<li><a href="${client_href(p.client)}">
				<span class="vx-ava vx-tone--${tone_of(p.title || p.client)}">${esc(
				initials(p.title || p.client)
			)}</span>
				<span class="vx-rows__main"><strong>${esc(p.title || p.client)}</strong><small>${esc(
				[p.mode, date(p.payment_date)].filter(Boolean).join(" · ")
			)}</small></span>
				<span class="vx-rows__side"><span class="vx-rows__amount">${esc(
					money(p.amount)
				)}</span><small class="vx-muted">${esc(
				__("Paid to {0}", [date(p.covers_until)])
			)}</small></span>
			</a></li>`
		);
		return `<section class="vx-card">
			<header class="vx-card__head">
				<span class="vx-card__icon vx-tone--green">${icon("receipt", "sm")}</span>
				<div><h2>${esc(__("Recent payments"))}</h2><small>${esc(__("Recorded on clients"))}</small></div>
			</header>
			${
				rows.length
					? `<ul class="vx-rows">${rows.join("")}</ul>`
					: `<p class="vx-empty">${icon("wallet", "lg")}<span>${esc(
							__("No payments recorded yet.")
					  )}</span></p>`
			}
		</section>`;
	}

	// Who used the client apps last, by name: what the people sync read from the workspaces.
	function people_html(people) {
		const rows = people.map(
			(p) => `<li><a href="/desk/vest-support/vest-client-user/${encodeURIComponent(p.name)}">
				<span class="vx-ava vx-tone--${tone_of(p.full_name)}">${esc(initials(p.full_name))}</span>
				<span class="vx-rows__main"><strong>${esc(p.full_name)}</strong><small>${esc(
				[p.title, p.email].filter(Boolean).join(" · ")
			)}</small></span>
				<span class="vx-rows__side"><small class="vx-muted" title="${esc(
					frappe.datetime.str_to_user(p.seen)
				)}">${esc(frappe.datetime.prettyDate(p.seen))}</small></span>
			</a></li>`
		);
		return `<section class="vx-card vx-speople">
			<header class="vx-card__head">
				<span class="vx-card__icon vx-tone--teal">${icon("users", "sm")}</span>
				<div><h2>${esc(__("Signed in recently"))}</h2><small>${esc(
			__("People using your clients' apps, latest first")
		)}</small></div>
				<a class="vx-card__more" href="/desk/vest-support/vest-client-user">${esc(__("All users"))}${icon(
			"arrow-right",
			"xs"
		)}</a>
			</header>
			${
				rows.length
					? `<ul class="vx-rows">${rows.join("")}</ul>`
					: `<p class="vx-empty">${icon("users", "lg")}<span>${esc(
							__("Nobody has signed in to a client workspace yet.")
					  )}</span></p>`
			}
		</section>`;
	}

	function plan_html(p, i) {
		const apps = p.apps.map((app) => ({ app }));
		return `<a class="vx-splan ${
			p.disabled ? "is-disabled" : ""
		}" href="/desk/vest-support/vest-plan/${encodeURIComponent(p.name)}" style="--i:${i}">
			<span class="vx-splan__head"><strong>${esc(p.name)}</strong>${
			p.trial
				? `<span class="vx-badge vx-tone--blue"><i></i>${esc(__("New sign-ups"))}</span>`
				: ""
		}${
			p.disabled
				? `<span class="vx-badge vx-tone--gray"><i></i>${esc(__("Disabled"))}</span>`
				: ""
		}</span>
			<span class="vx-splan__price"><b>${esc(money(p.price))}</b><small>${esc(
			__(p.period || "Monthly")
		)}</small></span>
			<span class="vx-crow__apps">${app_chips(apps)}</span>
			<small class="vx-splan__foot">${icon("building-2", "xs")}${esc(
			p.clients === 1 ? __("1 client") : __("{0} clients", [p.clients])
		)}</small>
		</a>`;
	}

	function filter_html() {
		if (!state.app) return "";
		const info = state.data.app_info[state.app];
		return `<button type="button" class="vx-capp is-on vx-tone--${esc(
			info.tone
		)} vx-sfilter" data-app="${esc(state.app)}">${esc(info.title)}${icon("x", "xs")}</button>`;
	}

	// ---- the page -------------------------------------------------------------------------

	function render() {
		const d = state.data;
		const me = (frappe.session.user_fullname || frappe.session.user || "").split(" ")[0];
		state.root.innerHTML = `
			<header class="vx-hello">
				<div>
					<h1>${esc(__("Vest Support"))}</h1>
					<p>${esc(
						__("Hi {0}, here is every client workspace and what it can use.", [me])
					)} <span class="vx-hello__date">${icon("calendar", "xs")}${esc(
			frappe.datetime.str_to_user(frappe.datetime.get_today())
		)}</span></p>
				</div>
				<div class="vx-hello__actions">
					<button type="button" class="btn btn-default" data-action="people">${icon("user-check")} ${esc(
			__("Read client users")
		)}</button>
					<button type="button" class="btn btn-default" data-action="refresh">${icon("refresh-cw")} ${esc(
			__("Refresh")
		)}</button>
					<button type="button" class="btn btn-primary" data-action="new-client">${icon("plus")} ${esc(
			__("New client")
		)}</button>
				</div>
			</header>

			<section class="vx-section">
				<h2 class="vx-section__title">${icon("activity", "sm")}${esc(
			__("Overview")
		)}<span class="vx-live"><i></i>${esc(__("Live"))}</span></h2>
				<div class="vx-kpis">${d.kpis.map(kpi_html).join("")}</div>
			</section>

			<section class="vx-section">
				<h2 class="vx-section__title">${icon("layout-grid", "sm")}${esc(
			__("Client apps")
		)}<span class="vx-section__note">${esc(
			__("Each app is sold on its own, and so are its modules and menus")
		)}</span></h2>
				<div class="vx-sapps">${d.apps.map(app_html).join("")}</div>
			</section>

			<div class="vx-grid-2 vx-support__mid">
				${attention_html(d.attention)}
				${payments_html(d.payments)}
			</div>

			<section class="vx-card vx-ctable" data-clients>
				<header class="vx-card__head">
					<span class="vx-card__icon vx-tone--orange">${icon("building-2", "sm")}</span>
					<div><h2>${esc(__("Clients"))}</h2><small>${esc(
			__("Plan, apps, payment and users of every workspace")
		)}</small></div>
					<span class="vx-ctable__filter">${filter_html()}</span>
					<label class="vx-ctable__search">${icon("search", "xs")}<input type="search" placeholder="${esc(
			__("Search clients")
		)}" value="${esc(state.query)}" aria-label="${esc(__("Search clients"))}"></label>
				</header>
				<div class="vx-crow vx-crow--head" role="row">
					<span role="columnheader">${esc(__("Client"))}</span>
					<span role="columnheader">${esc(__("Plan"))}</span>
					<span role="columnheader">${esc(__("Apps"))}</span>
					<span role="columnheader">${esc(__("Status"))}</span>
					<span role="columnheader">${esc(__("Paid until"))}</span>
					<span role="columnheader">${esc(__("Users"))}</span>
					<span role="columnheader"><span class="sr-only">${esc(__("Actions"))}</span></span>
				</div>
				<div class="vx-ctable__body" role="rowgroup">${table_html()}</div>
			</section>

			${people_html(d.recent_people || [])}

			<section class="vx-section">
				<h2 class="vx-section__title">${icon("layers", "sm")}${esc(
			__("Plans")
		)}<span class="vx-section__note">${esc(__("Apps ticked in each plan"))}</span></h2>
				<div class="vx-splans">${d.plans.map(plan_html).join("")}
					<a class="vx-splan vx-splan--new" href="/desk/vest-support/vest-plan/new">${icon(
						"plus",
						"md"
					)}<span>${esc(__("New plan"))}</span></a>
				</div>
			</section>`;
		state.root.classList.remove("is-loading");
		count_up(state.root);
	}

	function render_table() {
		const table = state.root.querySelector("[data-clients]");
		if (!table) return;
		table.querySelector(".vx-ctable__body").innerHTML = table_html();
		table.querySelector(".vx-ctable__filter").innerHTML = filter_html();
		state.root.querySelectorAll(".vx-sapp").forEach((el) => {
			const on = el.dataset.app === state.app;
			el.classList.toggle("is-on", on);
			el.setAttribute("aria-pressed", String(on));
			const go = el.querySelector(".vx-sapp__go");
			if (go)
				go.innerHTML = `${esc(
					on ? __("Showing its clients") : __("Show its clients")
				)}${icon(on ? "x" : "arrow-down", "xs")}`;
		});
	}

	// Numbers roll up to their value once, when the dashboard is drawn.
	function count_up(root) {
		if (reduce_motion()) return;
		root.querySelectorAll("[data-count]").forEach((el) => {
			const target = Number(el.dataset.count) || 0;
			if (!target) return;
			const fmt = (v) => (el.dataset.kind === "currency" ? money(v) : number(v));
			const final = el.textContent;
			const start = performance.now();
			const step = (now) => {
				const p = Math.min(1, (now - start) / 900);
				el.textContent =
					p < 1 ? fmt(Math.round(target * (1 - Math.pow(1 - p, 3)))) : final;
				if (p < 1) requestAnimationFrame(step);
			};
			requestAnimationFrame(step);
		});
	}

	function bind(root) {
		root.addEventListener("click", async (e) => {
			const target = e.target.closest(
				"[data-kpi], [data-app], [data-access], [data-people], [data-action]"
			);
			if (!target || !state.data) return;
			const { kpi, app, access, people, action } = target.dataset;
			if (kpi) {
				const k = state.data.kpis.find((x) => x.key === kpi);
				if (k?.route) frappe.set_route(...k.route);
			} else if (app) {
				state.app = state.app === app ? null : app;
				render_table();
				if (state.app && target.classList.contains("vx-sapp")) {
					root.querySelector("[data-clients]").scrollIntoView({
						behavior: reduce_motion() ? "auto" : "smooth",
						block: "start",
					});
				}
			} else if (access) {
				vest.open_access(access);
			} else if (people) {
				vest.open_people(people);
			} else if (action === "refresh") {
				load();
			} else if (action === "new-client") {
				frappe.new_doc("Vest Client");
			} else if (action === "people") {
				target.disabled = true;
				frappe.show_alert({
					message: __("Reading the users of every workspace…"),
					indicator: "blue",
				});
				try {
					await vest.refresh_people();
					await load();
				} finally {
					target.disabled = false;
				}
			}
		});
		root.addEventListener(
			"input",
			frappe.utils.debounce((e) => {
				if (!e.target.matches(".vx-ctable__search input")) return;
				state.query = e.target.value.trim();
				render_table();
			}, 150)
		);
	}

	return { mount, show, load };
})();
