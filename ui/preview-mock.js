// Preview only: when the page is opened in a normal browser (no pywebview), fake the API with sample data.
if (location.port === "8765") setTimeout(() => {
	if (window.pywebview) return;
	const versions = ["26.3", "26.2", "26.1.2", "26.1.1", "26.1", "1.21.11"].map((v) => ({ id: "nimbus:" + v, label: "Nimbus Client " + v, nimbus: true, installed: true }))
		.concat(["fabric-loader-0.20.1-26.1.1", "fabric-loader-0.20.1-1.21.11", "1.21.11", "1.20.6", "1.19.4", "1.18.2", "1.16.5", "1.8.9"].map((v, i) => ({ id: v, label: v, nimbus: false, installed: i < 4 })));
	const state = { accounts: ["Watrak", "PvPAlt", "Builder_01"], username: "Watrak", avatar: { url: "https://mc-heads.net/avatar/Watrak/48", source: "account" }, version: "nimbus:1.21.11", ram: 6144, jvm_args: "", resolution: "default", gc_preset: "g1gc", pinned_servers: ["mc.hypixel.net"], profiles: [], close_on_start: false, snapshots: false,
		remote: true, sync_options: true, seen_changelog: "1.0.12", versions, nimbus_versions: ["26.3", "26.2", "26.1.2", "26.1.1", "26.1", "1.21.11"], busy: false, running: false, max_ram: 32768 };
	const perf = [["sodium", "Sodium", "Modern rendering engine, far higher FPS."], ["lithium", "Lithium", "Faster game logic: physics, AI, chunk ticking."],
		["ferrite-core", "FerriteCore", "Lower memory use."], ["entityculling", "EntityCulling", "Skips drawing entities you cannot see."],
		["moreculling", "MoreCulling", "Skips drawing hidden block faces."], ["immediatelyfast", "ImmediatelyFast", "Faster HUD, text and entity rendering."]];
	const extras = [["betterf3", "BetterF3", "An editable, clearer debug HUD. Press F3 + M to configure."],
		["iris", "Iris Shaders", "Shader packs (needs Sodium)."], ["flashback", "Flashback", "Record and edit replays."],
		["entitytexturefeatures", "Entity Texture Features", "Emissive and random mob textures from packs."],
		["modmenu", "Mod Menu", "List of installed mods in the title screen."],
		["e4mc", "e4mc (Host World)", "Friends join the world you host from anywhere."]];
	const ICONS_MOCK = {
		sodium: "https://cdn.modrinth.com/data/AANobbMI/295862f4724dc3f78df3447ad6072b2dcd3ef0c9_96.webp",
		lithium: "https://cdn.modrinth.com/data/gvQqBUqZ/bcc8686c13af0143adf4285d741256af824f70b7_96.webp",
	};
	const proxy = { always: false, type: "SOCKS5", host: "127.0.0.1", port: "1080", user: "", pass: "", ready: true };
	const exploreHits = [
		{ id: "P7dR8mSH", slug: "fabric-api", title: "Fabric API", description: "Lightweight and modular API providing common hooks and intercompatibility measures utilized by mods using the Fabric toolchain.", author: "modmuss50", downloads: 291140000, categories: ["library"], date_modified: new Date(Date.now() - 3 * 86400000).toISOString(), icon: "" },
		{ id: "AANobbMI", slug: "sodium", title: "Sodium", description: "A modern rendering engine for Minecraft which greatly improves performance and reduces micro-stutter.", author: "jellysquid3", downloads: 255720000, categories: ["optimization"], date_modified: new Date(Date.now() - 4 * 3600000).toISOString(), icon: ICONS_MOCK.sodium },
		{ id: "YL57xq9U", slug: "iris", title: "Iris Shaders", description: "A modern shader pack loader for Minecraft intended to be compatible with existing OptiFine shader packs.", author: "coderbot", downloads: 197080000, categories: ["decoration", "optimization"], date_modified: new Date(Date.now() - 60 * 86400000).toISOString(), icon: ICONS_MOCK.iris },
		{ id: "NNAgCjsB", slug: "entityculling", title: "Entity Culling", description: "Using async path-tracing to hide Block-/Entities that are not visible.", author: "tr7zw", downloads: 191860000, categories: ["optimization"], date_modified: new Date(Date.now() - 16 * 3600000).toISOString(), icon: "" },
		{ id: "9s6osm5g", slug: "cloth-config", title: "Cloth Config API", description: "Configuration Library for Minecraft Mods.", author: "shedaniel", downloads: 188310000, categories: ["library"], date_modified: new Date(Date.now() - 62 * 86400000).toISOString(), icon: "" },
	];
	window.pywebview = { api: {
		state: async () => state,
		set: async (k, v) => { state[k] = v; if (k === "username") state.accounts = [v, ...state.accounts.filter((n) => n !== v)]; return true; },
		remove_account: async (n) => { state.accounts = state.accounts.filter((x) => x !== n); return true; },
		mods: async () => ({
			performance: perf.map(([slug, title, description]) => ({ slug, title, description, on: true, installed: true, version: "0.6.13", icon: ICONS_MOCK[slug] || "" })),
			extras: extras.map(([slug, title, description], i) => ({ slug, title, description, on: i === 0 || i === 5, installed: i === 0 || i === 5, version: "1.0.0", icon: ICONS_MOCK[slug] || "" })),
			installed: [{ id: "x", title: "Zoomify", file: "zoomify-2.14.jar", version: "2.14.2", enabled: true, icon: "" }],
			local: [{ file: "AutoSeller-1.0.0.jar", enabled: true, title: "Auto Seller", version: "1.0.0+mc1.21.11", author: "Watrak", description: "Custom local Fabric mod", icon: "" },
				{ file: "BlockBuilder-1.0.jar.disabled", enabled: false, title: "BlockBuilder", version: "1.0.0", author: "Tomasz", description: "Disabled custom mod", icon: "" }],
		}),
		check_mod_updates: async () => ({ count: 2, outdated: [{ slug: "sodium", latest: "0.6.14" }, { id: "x", latest: "2.15.0" }] }),
		toggle_mod_file: async () => true,
		import_mod_jar: async (_mc, name) => ({ ok: true, title: name }),
		pick_mod_jars: async () => ({ ok: true, count: 0 }),
		delete_local_mod: async () => true,
		open_crash_report: async () => true,
		copy_text: async () => true,
		toggle_pin_server: async (ip) => { const k = ip.toLowerCase(); state.pinned_servers = state.pinned_servers.includes(k) ? state.pinned_servers.filter((x) => x !== k) : [k, ...state.pinned_servers]; return state.pinned_servers; },
		create_profile: async (name, mc, ram) => { const p = { id: name.toLowerCase().replace(/\W+/g, "-"), name, mc, ram }; state.profiles.push(p); state.versions.unshift({ id: "profile:" + p.id, label: name, mc, ram, nimbus: true, profile: true, installed: true }); state.version = "profile:" + p.id; return { ok: true, profile: p }; },
		delete_profile: async (pid) => { state.profiles = state.profiles.filter((x) => x.id !== pid); state.versions = state.versions.filter((x) => x.id !== "profile:" + pid); return true; },
		skin_config: async () => ({ source: "Account", player: "", file: "", model: "Auto", files: [], avatar: state.avatar }),
		set_skin: async (src, player, file) => ({ ok: true, skin: { source: src, player, file, model: "Auto", files: [], avatar: state.avatar } }),
		pick_skin_file: async () => ({ ok: false, cancelled: true }),
		packs: async (kind) => kind === "shaderpacks" ? [{ file: "ComplementaryUnbound.zip", title: "Complementary Unbound", description: "High-performance shader pack", icon: "", enabled: true, size: 650000, is_dir: false }] : [{ file: "Faithful32x.zip", title: "Faithful 32x", description: "Classic 32x textures", icon: "", enabled: true, size: 12400000, is_dir: false }],
		toggle_pack: async () => true, delete_pack: async () => true, pick_packs: async () => ({ ok: true, count: 0 }), install_pack: async () => true,
		play_world: async () => true, backup_world: async (w) => ({ ok: true, file: w + "_backup.zip" }),
		search: async (q, _mc, cat) => exploreHits.filter((h) => (!q || h.title.toLowerCase().includes(q.toLowerCase())) && (!cat || h.categories.includes(cat))),
		worlds: async () => [{ name: "Survival SMP", folder: "Survival SMP", time: Date.now() / 1000 - 3600, icon: "" }, { name: "PvP Practice", folder: "PvP Practice", time: Date.now() / 1000 - 86400 * 3, icon: "" }],
		open_url: async () => true,
		servers: async () => [{ name: "Hypixel Network", ip: "mc.hypixel.net", icon: "" }, { name: "§bPvP Club", ip: "eu.mcpvp.club", icon: "" }, { name: "Minemen Club", ip: "eu.minemen.club", icon: "" }],
		join: async () => true, stop_game: async () => true,
		server_status: async (ip) => ip.includes("hypixel") ? { online: true, players: 41233, max: 200000, ms: 54 } : ip.includes("mcpvp") ? { online: true, players: 1240, max: 5000, ms: 32 } : { online: false },
		server_statuses: async (ips) => Object.fromEntries(ips.map((ip) => [ip, ip.includes("hypixel") ? { online: true, players: 41233, max: 200000, ms: 54 } : ip.includes("mcpvp") ? { online: true, players: 1240, max: 5000, ms: 32 } : { online: false }])),
		version: async () => ({ version: "1.0.10", source: "owner/repo", frozen: false }), check_update: async () => null, run_update: async () => "",
		screenshots: async () => Array.from({ length: 6 }, (_, i) => ({ name: `2026-11-2${i}_20.1${i}.png`, time: 1795300000 - i * 86400, size: 1, thumb: "" })),
		screenshots_preview: async () => ({ count: 6, thumb: "" }),
		screenshot_full: async () => "", screenshot_open: async () => true, screenshot_copy: async () => true, screenshot_delete: async () => true,
		proxy: async () => proxy, set_proxy: async (v) => Object.assign(proxy, v, { ready: !!v.host }), test_proxy: async () => "Works - tunnel open in 48 ms.",
		launch: async () => true, toggle_mod: async () => true, apply_mods: async () => true, update_mods: async () => true, install: async () => true,
		remove: async () => true, open_folder: async () => true, reimport: async () => true, minimize() {}, close() {}, toggle_fullscreen: async () => true, exit_fullscreen: async () => false, toggle_maximize: async () => true, focus_page: async () => true,
	} };
	window.dispatchEvent(new Event("pywebviewready"));
}, 250);
