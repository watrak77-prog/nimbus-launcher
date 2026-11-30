// Nimbus Launcher UI (Lunar-inspired architecture). Talks to Python via window.pywebview.api (app.py).
const api = () => window.pywebview.api;
const $ = (id) => document.getElementById(id);

let S = null;                 // last state from Python
let modsVersion = null;       // active Nimbus version on Mods / Explore pages
const modsByVer = {};         // cached mods() response per Nimbus version
const updatesByVer = {};      // cached check_mod_updates() per Nimbus version
let modsCache = null;         // last loaded mods object for modsVersion
let installedIds = new Set(); // installed Modrinth project IDs for modsVersion
let exploreCategory = "";     // active Modrinth category filter
let exploreType = "mod";      // mod | resourcepack | shader
let searchSeq = 0;            // monotonic counter to drop stale Modrinth responses
let lastCrash = null;         // last crash info from Python
let currentPage = "home";
const navHistory = ["home"];
let navPos = 0;
const packsCache = { resourcepacks: [], shaderpacks: [] };
let srvObserver = null;

const EXPLORE_CATS = {
	mod: [
		["optimization", "Optimization"], ["utility", "Utility"], ["decoration", "Decoration"], ["equipment", "Equipment"],
		["storage", "Storage"], ["library", "Library"], ["worldgen", "Worldgen"], ["social", "Social"],
	],
	resourcepack: [
		["combat", "PvP / Combat"], ["simplistic", "Simplistic"], ["realistic", "Realistic"], ["16x", "16x"],
		["32x", "32x"], ["tweaks", "Tweaks"], ["gui", "GUI"], ["audio", "Audio"],
	],
	shader: [
		["realistic", "Realistic"], ["vanilla-like", "Vanilla-like"], ["fantasy", "Fantasy"], ["high", "High"],
		["medium", "Medium"], ["low", "Low"], ["potato", "Potato"], ["screenshot", "Screenshot"],
	],
};

const ICONS = { performance: "i-bolt", extras: "i-puzzle" };

// Official Minecraft key art posters (local WebP in ui/art/ -> instant 0ms offline load)
const VERSION_THEMES = [
	{ match: /^26\.3/, art: "26_3", tag: "Wilderness Bound", title: "Wilderness Bound", desc: "Minecraft 26.3 Wilderness Bound drop with Nimbus Client's HUD editor, waypoints, and Fabric optimization stack." },
	{ match: /^26\.2/, art: "26_2", tag: "Chaos Cubed", title: "Chaos Cubed", desc: "Minecraft 26.2 Chaos Cubed drop with sulfur caves, Nimbus Client modules, and full Fabric support." },
	{ match: /^26\.1/, art: "26_1", tag: "Tiny Takeover", title: "Tiny Takeover", desc: "Minecraft 26.1 Tiny Takeover drop running on Fabric with Nimbus Client's PvP & utility suite." },
	{ match: /^1\.21/, art: "1_21", tag: "Tricky Trials", title: "Tricky Trials", desc: "The Tricky Trials era — rock-solid Fabric ecosystem with Sodium, Lithium, Iris, Flashback, and Nimbus Client." },
	{ match: /^1\.20/, art: "1_20", tag: "Trails & Tales", title: "Trails & Tales", desc: "Minecraft 1.20 Trails & Tales release." },
	{ match: /^1\.19/, art: "1_19", tag: "The Wild Update", title: "The Wild Update", desc: "Minecraft 1.19 The Wild Update." },
	{ match: /^1\.18/, art: "1_18", tag: "Caves & Cliffs II", title: "Caves & Cliffs II", desc: "Minecraft 1.18 Caves & Cliffs Part II." },
	{ match: /^1\.17/, art: "1_17", tag: "Caves & Cliffs I", title: "Caves & Cliffs I", desc: "Minecraft 1.17 Caves & Cliffs Part I." },
	{ match: /^1\.16/, art: "1_16", tag: "Nether Update", title: "Nether Update", desc: "Minecraft 1.16 Nether Update." },
	{ match: /^1\.14/, art: "1_14", tag: "Village & Pillage", title: "Village & Pillage", desc: "Minecraft 1.14 Village & Pillage." },
	{ match: /^1\.13/, art: "1_13", tag: "Update Aquatic", title: "Update Aquatic", desc: "Minecraft 1.13 Update Aquatic." },
	{ match: /^1\.12/, art: "1_12", tag: "World of Color", title: "World of Color", desc: "Minecraft 1.12 World of Color." },
	{ match: /^1\.8/,  art: "1_8",  tag: "Bountiful Update", title: "Bountiful Update", desc: "Classic Minecraft 1.8 Bountiful Update." },
];

function parseVersion(v) {
	const id = typeof v === "string" ? v : v.id;
	const installed = typeof v === "string" ? true : !!v.installed;
	if (id.startsWith("profile:")) {
		const pid = id.slice(8);
		const prof = (S && S.profiles || []).find((x) => x.id === pid) || (typeof v === "object" ? v : {});
		const mc = prof.mc || "1.21.11";
		const name = prof.name || prof.label || pid;
		const ram = Number(prof.ram || 0);
		const th = themeFor(mc);
		return {
			id, kind: "profile", pid, mc, ram,
			title: name, fullTitle: `${name} (${mc})`,
			badge: "PROFILE", sub: ram ? `Nimbus ${mc} · ${(ram / 1024).toFixed(0)} GB` : `Nimbus ${mc}`,
			installed: true, theme: th,
		};
	}
	if (id.startsWith("nimbus:")) {
		const mc = id.slice(7);
		const th = themeFor(mc);
		return { id, kind: "nimbus", mc, title: `Nimbus ${mc}`, fullTitle: `Nimbus Client ${mc}`, badge: "NIMBUS", sub: th.tag, installed: true, theme: th };
	}
	const fab = id.match(/^fabric-loader-([^-]+)-(.+)$/);
	if (fab) {
		const [, loaderVer, mc] = fab;
		const th = themeFor(mc);
		return { id, kind: "fabric", mc, loaderVer, title: `Fabric ${mc}`, fullTitle: `Fabric ${mc} (${loaderVer})`, badge: "FABRIC", sub: `Loader ${loaderVer}`, installed, theme: th };
	}
	const th = themeFor(id);
	const isClassic = id === "1.8.9" || (typeof v === "object" && !!v.classic);
	if (isClassic) {
		return {
			id, kind: "vanilla", classic: true, mc: id,
			title: `Minecraft ${id}`, fullTitle: `Minecraft ${id} (Vanilla)`,
			badge: installed ? "VANILLA" : "CLASSIC", sub: "Bountiful Update · Java 8", installed, theme: th,
		};
	}
	return { id, kind: "vanilla", classic: false, mc: id, title: `Minecraft ${id}`, fullTitle: `Minecraft ${id}`, badge: installed ? "VANILLA" : "DOWNLOAD", sub: th.tag, installed, theme: th };
}

function modsTargetFromVersion(id) {
	const s = String(id || "");
	if (s.startsWith("profile:")) return s;
	if (s.startsWith("nimbus:")) return s.slice(7);
	return null;
}

function targetDisplayName(target) {
	const t = String(target || "");
	if (t.startsWith("profile:")) {
		const p = (S && S.profiles || []).find((x) => x.id === t.slice(8));
		return p ? `${p.name} (${p.mc})` : t;
	}
	return "Nimbus Client " + t;
}

function targetBaseMc(target) {
	const t = String(target || "");
	if (t.startsWith("profile:")) {
		const p = (S && S.profiles || []).find((x) => x.id === t.slice(8));
		return p ? p.mc : (S && S.nimbus_versions && S.nimbus_versions[0]) || "1.21.11";
	}
	return t;
}

function themeFor(ver) {
	const raw = String(ver || "").replace(/^nimbus:/, "").replace(/^fabric-loader-[^-]+-/, "");
	return VERSION_THEMES.find((t) => t.match.test(raw))
		|| { art: "1_21", tag: "Minecraft", title: raw || "Release", desc: `Minecraft ${raw} release.` };
}

function toast(text) {
	const t = $("toast");
	t.textContent = text;
	t.classList.add("show");
	clearTimeout(t._h);
	t._h = setTimeout(() => t.classList.remove("show"), 2300);
}

function esc(s) {
	return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function modIconHtml(url, fallbackSymbol = "i-puzzle") {
	if (!url) return `<svg viewBox="0 0 24 24"><use href="#${fallbackSymbol}"/></svg>`;
	return `<img src="${esc(url)}" alt="" onerror="this.outerHTML='<svg viewBox=\\'0 0 24 24\\'><use href=\\'#${fallbackSymbol}\\'/></svg>'">`;
}

function fmtDownloads(n) {
	n = Number(n || 0);
	if (n >= 1e6) return (n / 1e6).toFixed(2).replace(/\.00$/, "") + "M";
	if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
	return String(n);
}

function timeAgo(iso) {
	if (!iso) return "";
	const sec = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000));
	if (isNaN(sec)) return "";
	if (sec < 3600) return Math.max(1, Math.floor(sec / 60)) + "m ago";
	if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
	if (sec < 2592000) return Math.floor(sec / 86400) + "d ago";
	if (sec < 31536000) return Math.floor(sec / 2592000) + "mo ago";
	return Math.floor(sec / 31536000) + "y ago";
}

// ------------------------------------------------------------------ callbacks from Python
window.onLog = (line) => {
	const log = $("log");
	log.textContent += line + "\n";
	if (log.textContent.length > 200000) log.textContent = log.textContent.slice(-150000);
	log.scrollTop = log.scrollHeight;
	if (!line.startsWith("  ")) $("status").textContent = line;
	if (!$("console").classList.contains("open")) $("tb-console-dot").classList.add("show");
};

window.onProgress = (done, total, label) => {
	$("progress").classList.add("show");
	$("progress-bar").style.width = Math.round((done / Math.max(1, total)) * 100) + "%";
	$("status").textContent = `Downloading ${label}  ${done}/${total}`;
	$("home-status-pill").textContent = `Downloading ${label}…`;
};

window.onPhase = (phase) => {
	const split = $("launch-split");
	split.classList.remove("busy", "running");
	if (phase === "Preparing") {
		split.classList.add("busy");
		$("launch-text").textContent = "PREPARING…";
		$("insp-launch-text").textContent = "Preparing…";
		$("mods-launch-text").textContent = "Preparing…";
		$("home-status-pill").textContent = "Preparing game…";
		$("progress").classList.add("show");
	} else if (phase === "Running") {
		split.classList.add("running");
		$("launch-text").textContent = "PLAYING";
		$("insp-launch-text").textContent = "Playing";
		$("mods-launch-text").textContent = "Playing";
		$("progress").classList.remove("show");
		tickPlaytime();
	} else {
		$("launch-text").textContent = "LAUNCH GAME";
		$("insp-launch-text").textContent = "Launch Game";
		$("mods-launch-text").textContent = "Launch Game";
		$("launch-sub").textContent = "";
		$("home-status-pill").textContent = "Ready to launch";
		$("progress").classList.remove("show");
		$("progress-bar").style.width = "0";
	}
};

window.onVersions = () => refresh();
window.onState = (s) => { S = s; renderAll(); };
window.onModsChanged = (mc) => {
	delete modsByVer[mc];
	delete updatesByVer[mc];
	if (mc === modsVersion) {
		loadMods(true);
		if (currentPage === "explore" && exploreType === "mod") doSearch();
	}
	renderHomePerf(true);
	toast("Mods updated");
};
window.onPacksChanged = (kind) => {
	loadPacks(kind);
	toast(kind === "shaderpacks" ? "Shader packs updated" : "Resource packs updated");
};

window.onCrash = (info) => {
	if (!info) return;
	lastCrash = info;
	$("crash-code").textContent = "Exit " + info.code;
	$("crash-summary").textContent = info.summary || "Minecraft exited unexpectedly.";
	$("crash-snippet").textContent = info.snippet || "(No log details available)";
	$("crash-open").style.display = info.report_path ? "inline-flex" : "none";
	$("crash-modal").classList.add("open");
};
$("crash-close").addEventListener("click", () => $("crash-modal").classList.remove("open"));
$("crash-copy").addEventListener("click", async () => {
	if (!lastCrash) return;
	const ok = await api().copy_text(`${lastCrash.summary}\n\n${lastCrash.snippet}`);
	toast(ok ? "Crash log copied to clipboard" : "Could not copy crash log");
});
$("crash-open").addEventListener("click", () => {
	if (lastCrash) api().open_crash_report(lastCrash.report_path || "");
});

let playTimer = null;
function tickPlaytime() {
	clearInterval(playTimer);
	const upd = () => {
		if (!S || !S.running || !S.started_at) { $("launch-sub").textContent = ""; return; }
		const sec = Math.max(0, Math.floor(Date.now() / 1000 - S.started_at));
		const h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60, s = sec % 60;
		const txt = (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
		$("launch-sub").textContent = txt;
		$("home-status-pill").textContent = "Playing · " + txt;
	};
	upd();
	playTimer = setInterval(() => {
		if (!$("launch-split").classList.contains("running")) { clearInterval(playTimer); return; }
		upd();
	}, 1000);
}

$("stop-game").addEventListener("click", async () => { if (await api().stop_game()) toast("Stopping the game…"); });

// ------------------------------------------------------------------ window controls & shortcuts
let winMax = false, winFull = false;
function winState() {
	document.body.classList.toggle("maxed", winMax || winFull);
	$("win-max-icon").setAttribute("d", winMax || winFull ? "M8.5 8.5h9v9h-9z M6 15.5V6h9.5" : "M6.5 6.5h11v11h-11z");
	$("win-max").title = winMax || winFull ? "Restore" : "Maximize (or double-click bar)";
}
async function toggleMax() {
	const r = await api().toggle_maximize();
	if (winFull) winFull = false; else winMax = !!r;
	winState();
}
$("win-max").addEventListener("click", toggleMax);
document.querySelector(".topbar").addEventListener("dblclick", (e) => {
	if (e.target.closest("button, input, select, .account-wrap")) return;
	toggleMax();
});
document.addEventListener("keydown", async (e) => {
	if (e.key === "F11") { e.preventDefault(); winFull = !!(await api().toggle_fullscreen()); winState(); }
	else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
		e.preventDefault();
		show("explore");
		setTimeout(() => $("search").focus(), 40);
	} else if (e.key === "Escape") {
		if ($("lightbox").classList.contains("open")) { closeShot(); return; }
		if ($("crash-modal").classList.contains("open")) { $("crash-modal").classList.remove("open"); return; }
		if ($("whatsnew").classList.contains("open")) { $("wn-ok").click(); return; }
		if ($("profile-modal").classList.contains("open")) { $("profile-modal").classList.remove("open"); return; }
		if ($("console").classList.contains("open")) { toggleConsole(false); return; }
		if (await api().exit_fullscreen() === false && winFull) { winFull = false; winState(); }
		else if (winFull) { winFull = false; winState(); }
	}
});

// ------------------------------------------------------------------ navigation & breadcrumbs
function updateBreadcrumb() {
	const ver = modsVersion || (S && S.version.startsWith("nimbus:") ? S.version.slice(7) : "");
	const map = {
		home: "<b>Launchpad</b>",
		versions: "Versions / <b>Nimbus Client</b>",
		mods: `Versions / Nimbus Client / <b>${esc(ver)}</b> / Mods`,
		explore: "Explore / <b>Mods</b>",
		servers: "<b>Servers</b>",
		shots: "<b>Gallery</b>",
		settings: "<b>Settings</b>",
	};
	$("breadcrumb").innerHTML = map[currentPage] || "<b>Launchpad</b>";
	$("nav-back").disabled = navPos <= 0;
	$("nav-fwd").disabled = navPos >= navHistory.length - 1;
}

function show(page, push = true) {
	if (!page) return;
	currentPage = page;
	if (push && navHistory[navPos] !== page) {
		navHistory.splice(navPos + 1);
		navHistory.push(page);
		navPos = navHistory.length - 1;
	}
	document.querySelectorAll(".rail-btn[data-page]").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
	document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + page));
	updateBreadcrumb();
	if (page === "home") { loadHomeServers(); loadHomeShotsPreview(); loadProxyBadge(); }
	if (page === "versions") { renderVersionsGrid(); renderInspector(); }
	if (page === "mods") { loadMods(); renderModsInspector(); }
	if (page === "explore") { syncExploreVersion(); doSearch(); }
	if (page === "servers") loadServers();
	if (page === "settings") { loadProxy(); loadSkinConfig(); }
	if (page === "shots") loadShots();
}

document.querySelectorAll(".rail-btn[data-page]").forEach((b) => b.addEventListener("click", () => show(b.dataset.page)));
document.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", (e) => {
	e.stopPropagation();
	show(b.dataset.goto);
}));
$("brand-btn").addEventListener("click", () => show("home"));
$("tb-search").addEventListener("click", () => { show("explore"); setTimeout(() => $("search").focus(), 40); });
$("nav-back").addEventListener("click", () => { if (navPos > 0) { navPos--; show(navHistory[navPos], false); } });
$("nav-fwd").addEventListener("click", () => { if (navPos < navHistory.length - 1) { navPos++; show(navHistory[navPos], false); } });
$("hero-gear").addEventListener("click", () => {
	const t = modsTargetFromVersion(S && S.version);
	if (t) { modsVersion = t; show("mods"); }
	else show("settings");
});
$("add-content-btn").addEventListener("click", () => { setExploreType("mod"); show("explore"); });

// Mods subtabs (Mods / Resource Packs / Shaders / Worlds)
document.querySelectorAll(".subtab[data-subtab]").forEach((t) => t.addEventListener("click", () => {
	document.querySelectorAll(".subtab[data-subtab]").forEach((x) => x.classList.toggle("active", x === t));
	document.querySelectorAll(".subpane").forEach((p) => p.classList.toggle("active", p.id === "subpane-" + t.dataset.subtab));
	if (t.dataset.subtab === "worlds") loadWorlds();
	if (t.dataset.subtab === "resourcepacks") loadPacks("resourcepacks");
	if (t.dataset.subtab === "shaderpacks") loadPacks("shaderpacks");
}));

// ------------------------------------------------------------------ console drawer
function toggleConsole(force) {
	const c = $("console");
	const open = typeof force === "boolean" ? force : !c.classList.contains("open");
	c.classList.toggle("open", open);
	$("tb-console").classList.toggle("active", open);
	if (open) $("tb-console-dot").classList.remove("show");
}
$("tb-console").addEventListener("click", () => toggleConsole());
$("console-close").addEventListener("click", () => toggleConsole(false));
$("console-clear").addEventListener("click", () => { $("log").textContent = ""; });

// ------------------------------------------------------------------ state & rendering
async function refresh() {
	S = await api().state();
	renderAll();
}

function versionLabel(id) {
	if (!id) return "";
	return parseVersion(id).fullTitle;
}

function isNimbus(id = S && S.version) {
	const s = String(id || "");
	return s.startsWith("nimbus:") || s.startsWith("profile:");
}

function renderAvatarEl(el, name, url) {
	const letter = esc((name || "G")[0].toUpperCase());
	el.style.background = avatarColor(name || "G");
	if (url) {
		el.innerHTML = `<img src="${esc(url)}" alt="" onerror="this.parentElement.textContent='${letter}'">`;
	} else {
		el.textContent = (name || "G")[0].toUpperCase();
	}
}

function renderAll() {
	if (!S) return;
	const user = S.username || "Gracz";
	const avUrl = S.avatar && S.avatar.url ? S.avatar.url : "";
	$("account-name").textContent = user;
	renderAvatarEl($("avatar"), user, avUrl);
	$("greet-name").textContent = user;
	renderAvatarEl($("greet-avatar"), user, avUrl);
	renderAccounts();

	// Launch CTA & System Profile Card
	const pv = parseVersion(S.version);
	const nim = pv.kind === "nimbus" || pv.kind === "profile";
	const hasFabric = nim || pv.kind === "fabric";
	$("launch-ver-label").textContent = pv.fullTitle;
	$("launch-loader-tag").textContent = hasFabric ? "with Fabric" : "Vanilla";
	$("sys-version").textContent = pv.fullTitle;
	$("sys-loader").textContent = hasFabric ? "Fabric" : "Vanilla";
	$("sys-loader").className = "loader-badge" + (hasFabric ? "" : " vanilla");
	const effRam = (pv.kind === "profile" && pv.ram >= 1024) ? pv.ram : S.ram;
	const ramGb = (effRam / 1024).toFixed(effRam % 1024 ? 1 : 0);
	const maxGb = Math.max(2, Math.round(S.max_ram / 1024));
	$("sys-ram").textContent = `${ramGb} GB / ${maxGb} GB`;
	$("sys-ram-bar").style.width = Math.min(100, Math.round((effRam / Math.max(1024, S.max_ram)) * 100)) + "%";

	renderVersionMenu();
	renderSettings();
	renderHomePerf();

	if (!S.busy && !S.running) onPhase("Idle");
	if (S.running) onPhase("Running");

	// Sync Nimbus version + custom profile selectors
	const profileTargets = (S.profiles || []).map((p) => ({ val: "profile:" + p.id, label: `${p.name} (${p.mc})` }));
	const allTargets = [...profileTargets.map((x) => x.val), ...S.nimbus_versions];
	const fromSel = modsTargetFromVersion(S.version);
	const current = modsVersion && allTargets.includes(modsVersion)
		? modsVersion
		: (fromSel && allTargets.includes(fromSel) ? fromSel : S.nimbus_versions[0]);
	modsVersion = current;
	const opts = [
		...profileTargets.map((p) => `<option value="${esc(p.val)}">★ ${esc(p.label)}</option>`),
		...S.nimbus_versions.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`),
	].join("");
	$("mods-version").innerHTML = opts;
	$("mods-version").value = current;
	$("explore-version").innerHTML = opts;
	$("explore-version").value = current;

	updateBreadcrumb();
	if (currentPage === "versions") { renderVersionsGrid(); renderInspector(); }
	if (currentPage === "mods") renderModsInspector();
}

function renderVersionMenu() {
	const menu = $("version-menu");
	const profiles = S.versions.filter((v) => v.profile).map(parseVersion);
	const nimbus = S.versions.filter((v) => v.nimbus && !v.profile).map(parseVersion);
	const classic = S.versions.filter((v) => !v.nimbus && (v.classic || v.id === "1.8.9")).map(parseVersion);
	const other = S.versions.filter((v) => !v.nimbus && !(v.classic || v.id === "1.8.9")).slice(0, 40).map(parseVersion);
	const item = (p) => `<button class="vm-item ${p.id === S.version ? "sel" : ""}" data-id="${esc(p.id)}">
		<span>${esc(p.fullTitle)}</span>${p.kind === "profile" ? '<span class="vm-tag">PROFILE</span>' : p.kind === "nimbus" ? '<span class="vm-tag">NIMBUS</span>' : p.classic ? '<span class="vm-tag">VANILLA</span>' : p.kind === "fabric" ? '<span class="vm-tag">FABRIC</span>' : p.installed ? "" : '<span class="vm-tag dl">DOWNLOAD</span>'}</button>`;
	menu.innerHTML = (profiles.length ? `<div class="vm-group">CUSTOM PROFILES</div>${profiles.map(item).join("")}` : "") +
		`<div class="vm-group">NIMBUS CLIENT</div>${nimbus.map(item).join("")}` +
		(classic.length ? `<div class="vm-group">CLASSIC VANILLA</div>${classic.map(item).join("")}` : "") +
		`<div class="vm-group">VANILLA &amp; FABRIC</div>${other.map(item).join("")}`;
	menu.querySelectorAll(".vm-item").forEach((b) => b.addEventListener("click", async (e) => {
		e.stopPropagation();
		await selectVersion(b.dataset.id);
		menu.classList.remove("open");
	}));
}

async function selectVersion(id) {
	await api().set("version", id);
	const t = modsTargetFromVersion(id);
	if (t) modsVersion = t;
	await refresh();
}

$("version-btn").addEventListener("click", (e) => {
	e.stopPropagation();
	$("version-menu").classList.toggle("open");
});
document.addEventListener("click", (e) => {
	if (!$("launch-split").contains(e.target)) $("version-menu").classList.remove("open");
});

async function startLaunch() {
	if (!S || S.busy || S.running) return;
	$("log").textContent = "";
	const ok = await api().launch();
	if (ok) { S.busy = true; onPhase("Preparing"); }
}
$("launch").addEventListener("click", startLaunch);
$("insp-launch-btn").addEventListener("click", () => { show("home"); startLaunch(); });
$("mods-launch-btn").addEventListener("click", async () => {
	if (modsVersion) {
		const targetVer = modsVersion.startsWith("profile:") ? modsVersion : ("nimbus:" + modsVersion);
		if (S.version !== targetVer) await selectVersion(targetVer);
	}
	show("home");
	startLaunch();
});

async function getModsCached(mc, force = false) {
	if (!mc) return null;
	if (!force && modsByVer[mc]) return modsByVer[mc];
	const m = await api().mods(mc);
	modsByVer[mc] = m;
	return m;
}

// ------------------------------------------------------------------ HOME: performance, shots preview, proxy badge
async function renderHomePerf(force = false) {
	if (!S) return;
	const mc = modsTargetFromVersion(S.version) || S.nimbus_versions[0];
	if (!mc) return;
	const m = await getModsCached(mc, force);
	if (!m) return;
	const activeCount = m.performance.filter((p) => p.on).length;
	$("feat-perf-count").textContent = `${activeCount}/${m.performance.length} Active`;
	$("home-mod-count").textContent = `(${m.performance.filter((p) => p.on).length + m.extras.filter((p) => p.on).length + m.installed.length} mods active)`;
	$("home-perf").innerHTML = m.performance.map((p) =>
		`<span class="perf-pill"><span class="d ${p.on ? "on" : ""}"></span>${esc(p.title)}</span>`).join("");
}

async function loadHomeShotsPreview() {
	try {
		const res = await api().screenshots_preview();
		$("feat-shots-count").textContent = res.count ? `${res.count} captures` : "Press F2 in game";
		const card = document.querySelector(".feat-shots");
		const bg = $("feat-shots-bg");
		if (res.thumb) {
			bg.style.backgroundImage = `url(${res.thumb})`;
			card.classList.add("has-shot");
		} else {
			bg.style.backgroundImage = "";
			card.classList.remove("has-shot");
		}
	} catch { /* ignore */ }
}

async function loadProxyBadge() {
	const p = await api().proxy();
	proxyReady = !!p.ready;
	proxyLabel = p.ready ? `${p.type} ${p.host}:${p.port}` : "";
	$("feat-proxy-pill").textContent = p.ready ? (p.always ? "Proxy: Always On" : "Proxy: Ready") : "Proxy: Off";
}

// ------------------------------------------------------------------ VERSIONS PAGE (Official Artwork Posters)
function renderVersionsGrid() {
	if (!S) return;
	const filter = $("ver-filter").value;
	const q = $("ver-search").value.trim().toLowerCase();
	const sort = $("ver-sort").value;
	let parsed = S.versions.map(parseVersion).filter((p) => {
		if (filter === "profile" && p.kind !== "profile") return false;
		if (filter === "nimbus" && p.kind !== "nimbus") return false;
		if (filter === "fabric" && p.kind !== "fabric") return false;
		if (filter === "vanilla" && p.kind !== "vanilla") return false;
		if (q && !(p.title + " " + p.mc + " " + p.sub + " " + p.id).toLowerCase().includes(q)) return false;
		return true;
	});
	if (sort === "oldest") parsed = [...parsed].reverse();
	parsed = parsed.slice(0, 60);

	const cardHtml = (p) => {
		const sel = p.id === S.version;
		const chipCls = p.kind === "profile" ? "profile" : p.kind === "nimbus" ? "nimbus" : p.kind === "fabric" ? "fabric" : p.installed ? "" : "dl";
		const chipIcon = (p.kind === "nimbus" || p.kind === "profile") ? '<svg viewBox="0 0 24 24"><use href="#i-logo"/></svg>' : "";
		return `<div class="ver-card ${p.kind} ${sel ? "selected" : ""}" data-vid="${esc(p.id)}">
			<div class="ver-poster">
				${p.kind === "profile" ? `<button class="ver-del-btn" data-del-profile="${esc(p.pid)}" title="Delete profile">✕</button>` : ""}
				<img class="ver-poster-img" src="art/${esc(p.theme.art)}.webp" alt="" loading="lazy" decoding="async">
				<div class="ver-art">
					<div class="ver-art-top"><span class="ver-chip ${chipCls}">${chipIcon}${esc(p.badge)}</span></div>
					<div class="ver-art-bot">
						<div class="ver-art-num">${esc(p.mc)}</div>
						<div class="ver-art-sub">${esc(p.sub)}</div>
					</div>
				</div>
			</div>
			<div class="ver-foot">
				<span class="ver-name" title="${esc(p.fullTitle)}">${esc(p.title)}</span>
				<button class="ver-play-btn" data-launch-vid="${esc(p.id)}" title="Launch ${esc(p.fullTitle)}"><svg viewBox="0 0 24 24"><use href="#i-play"/></svg></button>
			</div>
		</div>`;
	};

	const grid = $("version-grid");
	if (!parsed.length) {
		grid.innerHTML = '<div class="empty">No matching versions found.</div>';
		return;
	}
	if (filter === "all" && !q) {
		const prof = parsed.filter((p) => p.kind === "profile");
		const nim = parsed.filter((p) => p.kind === "nimbus");
		const classic = parsed.filter((p) => p.classic);
		const other = parsed.filter((p) => p.kind !== "nimbus" && p.kind !== "profile" && !p.classic);
		grid.innerHTML =
			(prof.length ? `<div class="ver-section-head"><svg viewBox="0 0 24 24"><use href="#i-star"/></svg>Custom Profiles <span class="vsh-count">(${prof.length})</span></div><div class="ver-section-grid">${prof.map(cardHtml).join("")}</div>` : "") +
			(nim.length ? `<div class="ver-section-head"><svg viewBox="0 0 24 24"><use href="#i-logo"/></svg>Nimbus Client <span class="vsh-count">(${nim.length})</span></div><div class="ver-section-grid">${nim.map(cardHtml).join("")}</div>` : "") +
			(classic.length ? `<div class="ver-section-head">Classic Vanilla <span class="vsh-count">(${classic.length})</span></div><div class="ver-section-grid">${classic.map(cardHtml).join("")}</div>` : "") +
			(other.length ? `<div class="ver-section-head">Vanilla &amp; Fabric <span class="vsh-count">(${other.length})</span></div><div class="ver-section-grid">${other.map(cardHtml).join("")}</div>` : "");
	} else {
		grid.innerHTML = `<div class="ver-section-grid">${parsed.map(cardHtml).join("")}</div>`;
	}

	grid.querySelectorAll(".ver-card").forEach((c) => {
		c.addEventListener("click", async () => {
			await selectVersion(c.dataset.vid);
			renderVersionsGrid();
			renderInspector();
		});
		c.addEventListener("dblclick", async () => {
			await selectVersion(c.dataset.vid);
			const t = modsTargetFromVersion(c.dataset.vid);
			if (t) { modsVersion = t; show("mods"); }
		});
	});
	grid.querySelectorAll(".ver-del-btn").forEach((b) => {
		b.addEventListener("click", async (e) => {
			e.stopPropagation();
			const ok = await api().delete_profile(b.dataset.delProfile);
			if (ok) { toast("Profile deleted"); await refresh(); }
		});
	});
	grid.querySelectorAll(".ver-play-btn").forEach((b) => {
		b.addEventListener("click", async (e) => {
			e.stopPropagation();
			await selectVersion(b.dataset.launchVid);
			show("home");
			startLaunch();
		});
	});
}

function renderInspector() {
	if (!S) return;
	const p = parseVersion(S.version);
	$("insp-art").style.backgroundImage = `url(art/${p.theme.art}_wide.webp)`;
	$("insp-art-title").textContent = p.theme.title;
	$("insp-title").textContent = p.fullTitle;
	$("insp-desc").textContent = p.kind === "profile"
		? `Custom Nimbus profile based on Minecraft ${p.mc} with its own isolated mods folder.`
		: p.theme.desc;

	const sel = $("insp-version-select");
	const shown = S.versions.slice(0, 60);
	if (S.version && !shown.some((v) => v.id === S.version)) {
		const found = S.versions.find((v) => v.id === S.version);
		if (found) shown.push(found);
	}
	sel.innerHTML = shown.map((v) => {
		const pv = parseVersion(v);
		return `<option value="${esc(pv.id)}">${esc(pv.fullTitle)}</option>`;
	}).join("");
	sel.value = S.version;

	const isNim = p.kind === "nimbus" || p.kind === "profile";
	$("insp-loaders").innerHTML = isNim || p.kind === "fabric"
		? '<span class="loader-chip active"><span class="lc-check">✓</span>Fabric</span>'
		: '<span class="loader-chip active"><span class="lc-check">✓</span>Vanilla</span>';
	$("insp-open-mods").disabled = !isNim;
	$("ver-manage-btn").style.display = isNim ? "inline-flex" : "none";
}

$("ver-filter").addEventListener("change", renderVersionsGrid);
$("ver-search").addEventListener("input", renderVersionsGrid);
$("ver-sort").addEventListener("change", renderVersionsGrid);
$("insp-version-select").addEventListener("change", async (e) => {
	await selectVersion(e.target.value);
	renderVersionsGrid();
	renderInspector();
});
$("insp-open-mods").addEventListener("click", () => {
	const t = modsTargetFromVersion(S.version);
	if (t) { modsVersion = t; show("mods"); }
});
$("ver-manage-btn").addEventListener("click", () => {
	const t = modsTargetFromVersion(S.version);
	if (t) { modsVersion = t; show("mods"); }
});

// New Custom Profile modal
$("new-profile-btn").addEventListener("click", () => {
	if (!S) return;
	$("prof-name").value = "";
	$("prof-mc").innerHTML = S.nimbus_versions.map((v) => `<option value="${esc(v)}">Nimbus Client ${esc(v)}</option>`).join("");
	$("prof-ram").value = "0";
	$("profile-modal").classList.add("open");
	setTimeout(() => $("prof-name").focus(), 40);
});
$("prof-cancel").addEventListener("click", () => $("profile-modal").classList.remove("open"));
$("prof-create").addEventListener("click", async () => {
	const name = $("prof-name").value.trim();
	const mc = $("prof-mc").value;
	const ram = parseInt($("prof-ram").value || "0", 10);
	const res = await api().create_profile(name, mc, ram);
	if (!res || !res.ok) { toast((res && res.error) || "Could not create profile"); return; }
	$("profile-modal").classList.remove("open");
	toast(`Created profile "${res.profile.name}"`);
	await refresh();
});
$("prof-name").addEventListener("keydown", (e) => { if (e.key === "Enter") $("prof-create").click(); });

// ------------------------------------------------------------------ MODS CONTENT PAGE (Lunar Screenshot 3)
function renderModsInspector() {
	if (!modsVersion) return;
	const mc = targetBaseMc(modsVersion);
	const th = themeFor(mc);
	const title = targetDisplayName(modsVersion);
	$("mods-insp-art").style.backgroundImage = `url(art/${th.art}_wide.webp)`;
	$("mods-insp-art-title").textContent = th.title;
	$("mods-insp-title").textContent = title;
	$("mods-for").textContent = title.toUpperCase();
	updateBreadcrumb();
}

$("mods-version").addEventListener("change", (e) => {
	modsVersion = e.target.value;
	$("explore-version").value = modsVersion;
	renderModsInspector();
	loadMods();
});
$("mods-cat-filter").addEventListener("change", renderModRows);
$("mods-filter-input").addEventListener("input", renderModRows);
$("mods-sort").addEventListener("change", renderModRows);

async function loadMods(force = false) {
	if (!modsVersion) return;
	renderModsInspector();
	$("mods-drop-ver").textContent = `Installs directly into Nimbus Client ${modsVersion}`;
	const m = await getModsCached(modsVersion, force);
	if (!m) return;
	modsCache = m;
	installedIds = new Set(m.installed.map((p) => p.id));
	const localList = m.local || [];
	const enabledCurated = m.performance.filter((p) => p.on).length + m.extras.filter((p) => p.on).length;
	const enabledInstalled = m.installed.filter((p) => p.enabled !== false).length;
	const enabledLocal = localList.filter((p) => p.enabled).length;
	$("mods-stat-on").textContent = String(enabledCurated + enabledInstalled + enabledLocal);
	$("mods-stat-custom").textContent = String(m.installed.length + localList.length);
	$("explore-installed-summary").textContent = `${enabledCurated + enabledInstalled + enabledLocal} Mods on ${modsVersion}`;
	renderModRows();
	renderHomePerf();
	checkModUpdatesAsync(modsVersion, force);
}

async function checkModUpdatesAsync(mc, force = false) {
	if (!mc || !api().check_mod_updates) return;
	const applyBadge = (res) => {
		if (mc !== modsVersion) return;
		const n = res && res.count ? res.count : 0;
		$("update-mods-label").textContent = n > 0 ? `Update (${n})` : "Update";
		renderModRows();
	};
	if (!force && updatesByVer[mc]) {
		applyBadge(updatesByVer[mc]);
		return;
	}
	$("update-mods-label").textContent = "Update";
	const res = await api().check_mod_updates(mc, force);
	updatesByVer[mc] = res || { count: 0, outdated: [] };
	applyBadge(updatesByVer[mc]);
}

function renderModRows() {
	if (!modsCache) return;
	const cat = $("mods-cat-filter").value;
	const q = $("mods-filter-input").value.trim().toLowerCase();
	const sort = $("mods-sort").value;
	const box = $("mod-rows");
	const updInfo = updatesByVer[modsVersion] || { outdated: [] };
	const outdatedMap = new Map();
	for (const o of updInfo.outdated || []) {
		if (o.id) outdatedMap.set(o.id, o.latest || "");
		if (o.slug) outdatedMap.set(o.slug, o.latest || "");
	}

	let items = [];
	if (cat === "all" || cat === "performance") {
		items.push(...modsCache.performance.map((p) => ({ ...p, kind: "performance" })));
	}
	if (cat === "all" || cat === "extras") {
		items.push(...modsCache.extras.map((p) => ({ ...p, kind: "extras" })));
	}
	if (cat === "all" || cat === "added") {
		items.push(...modsCache.installed.map((p) => ({
			...p, kind: "added", on: p.enabled !== false, description: p.file || "Installed from Modrinth",
		})));
		items.push(...(modsCache.local || []).map((p) => ({
			...p, kind: "local", on: !!p.enabled,
		})));
	}
	if (q) {
		items = items.filter((p) => (p.title + " " + (p.description || "") + " " + (p.author || "")).toLowerCase().includes(q));
	}
	if (sort === "az") items.sort((a, b) => a.title.localeCompare(b.title));
	else if (sort === "enabled") items.sort((a, b) => Number(b.on) - Number(a.on) || a.title.localeCompare(b.title));

	if (!items.length) {
		box.innerHTML = '<div class="empty">No mods match this filter. Drag &amp; drop a .jar file here or click "+ Add Mods".</div>';
		return;
	}

	const rowHtml = (p) => {
		const isAdded = p.kind === "added";
		const isLocal = p.kind === "local";
		const tagClass = p.kind === "performance" ? "perf" : p.kind === "extras" ? "extra" : isLocal ? "local" : "";
		const tagText = p.kind === "performance" ? "Performance" : p.kind === "extras" ? "Extra" : isLocal ? "Local .jar" : "Modrinth";
		const ico = modIconHtml(p.icon, ICONS[p.kind] || "i-puzzle");
		const hasUpd = outdatedMap.has(p.slug) || outdatedMap.has(p.id);
		const latestVer = outdatedMap.get(p.slug) || outdatedMap.get(p.id) || "";
		const subParts = [];
		if (p.author) subParts.push("by " + p.author);
		if (p.description) subParts.push(p.description);
		let acts = "";
		if (isAdded) {
			acts = `<button class="pill-switch ${p.on ? "on" : ""}" data-toggle-file="${esc(p.file)}" title="${p.on ? "Disable" : "Enable"}"></button>
				<button class="rm-btn" title="Remove mod" data-remove="${esc(p.id)}"><svg viewBox="0 0 24 24"><use href="#i-trash"/></svg></button>`;
		} else if (isLocal) {
			acts = `<button class="pill-switch ${p.on ? "on" : ""}" data-toggle-file="${esc(p.file)}" title="${p.on ? "Disable" : "Enable"}"></button>
				<button class="rm-btn" title="Delete .jar" data-delete-local="${esc(p.file)}"><svg viewBox="0 0 24 24"><use href="#i-trash"/></svg></button>`;
		} else {
			acts = `<button class="pill-switch ${p.on ? "on" : ""}" data-slug="${esc(p.slug)}" title="${p.on ? "Disable" : "Enable"}"></button>`;
		}
		return `<div class="mod-row ${p.on ? "" : "disabled"}">
			<div class="mod-icon">${ico}</div>
			<div class="mod-info">
				<div class="mod-head-line">
					<span class="mod-name">${esc(p.title)}</span>
					<span class="mod-pill ${tagClass}">${tagText}</span>
					${hasUpd ? `<span class="mod-pill upd" title="Update available: ${esc(latestVer)}">↑ Update</span>` : ""}
					${p.on && p.held ? `<span class="mod-pill held">Waiting for ${esc(modsVersion)} build</span>` : ""}
				</div>
				<div class="mod-sub">${esc(subParts.join(" · "))}</div>
				${p.version ? `<div class="mod-ver">v${esc(p.version)}</div>` : ""}
			</div>
			<div class="mod-acts">${acts}</div>
		</div>`;
	};

	if (sort === "group" && cat === "all" && !q) {
		const perf = items.filter((i) => i.kind === "performance");
		const ext = items.filter((i) => i.kind === "extras");
		const add = items.filter((i) => i.kind === "added");
		const loc = items.filter((i) => i.kind === "local");
		box.innerHTML =
			`<div class="mod-group-label">Performance Stack <span>Lunar's Fabric optimization bundle</span></div>${perf.map(rowHtml).join("")}` +
			`<div class="mod-group-label">Extras <span>Optional client integrations</span></div>${ext.map(rowHtml).join("")}` +
			`<div class="mod-group-label">Added from Modrinth <span>${add.length} installed</span></div>${add.length ? add.map(rowHtml).join("") : '<div class="empty">No Modrinth mods yet. Click "+ Add Mods" to browse.</div>'}` +
			`<div class="mod-group-label">Local .jar Mods <span>${loc.length} custom · drag &amp; drop any .jar here</span></div>${loc.length ? loc.map(rowHtml).join("") : '<div class="empty">Drag &amp; drop custom .jar files here or click the upload button above.</div>'}`;
	} else {
		box.innerHTML = items.map(rowHtml).join("");
	}

	box.querySelectorAll(".pill-switch[data-slug]").forEach((b) => b.addEventListener("click", async () => {
		const on = !b.classList.contains("on");
		b.classList.toggle("on", on);
		b.classList.add("working");
		await api().toggle_mod(b.dataset.slug, on);
		await api().apply_mods(modsVersion);
	}));
	box.querySelectorAll(".pill-switch[data-toggle-file]").forEach((b) => b.addEventListener("click", async () => {
		const on = !b.classList.contains("on");
		b.classList.toggle("on", on);
		b.classList.add("working");
		await api().toggle_mod_file(modsVersion, b.dataset.toggleFile, on);
	}));
	box.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", async () => {
		await api().remove(b.dataset.remove, modsVersion);
	}));
	box.querySelectorAll("[data-delete-local]").forEach((b) => b.addEventListener("click", async () => {
		await api().delete_local_mod(modsVersion, b.dataset.deleteLocal);
	}));
}

// Local .jar Drag & Drop + File Picker on Installed Mods page
$("import-jar-btn").addEventListener("click", async () => {
	if (!modsVersion || !api().pick_mod_jars) return;
	const r = await api().pick_mod_jars(modsVersion);
	if (r && r.count > 0) toast(`Imported ${r.count} mod(s)`);
});

(() => {
	const page = $("page-mods");
	let dragDepth = 0;
	const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
	page.addEventListener("dragenter", (e) => {
		if (!hasFiles(e)) return;
		e.preventDefault();
		dragDepth++;
		page.classList.add("drag-over");
	});
	page.addEventListener("dragover", (e) => {
		if (!hasFiles(e)) return;
		e.preventDefault();
		e.dataTransfer.dropEffect = "copy";
	});
	page.addEventListener("dragleave", () => {
		dragDepth = Math.max(0, dragDepth - 1);
		if (dragDepth === 0) page.classList.remove("drag-over");
	});
	page.addEventListener("drop", async (e) => {
		e.preventDefault();
		dragDepth = 0;
		page.classList.remove("drag-over");
		if (!modsVersion || !e.dataTransfer || !e.dataTransfer.files) return;
		const files = Array.from(e.dataTransfer.files).filter((f) => f.name.toLowerCase().endsWith(".jar"));
		if (!files.length) { toast("Drop .jar mod files only"); return; }
		let okCount = 0;
		for (const f of files) {
			const b64 = await new Promise((resolve) => {
				const reader = new FileReader();
				reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
				reader.onerror = () => resolve("");
				reader.readAsDataURL(f);
			});
			if (!b64) continue;
			const r = await api().import_mod_jar(modsVersion, f.name, b64);
			if (r && r.ok) okCount++;
			else if (r && r.error) toast(r.error);
		}
		if (okCount) toast(`Imported ${okCount} custom mod(s)`);
	});
})();

async function loadPacks(kind) {
	const box = $(kind === "shaderpacks" ? "sp-rows" : "rp-rows");
	if (!box) return;
	box.innerHTML = '<div class="empty">Loading…</div>';
	packsCache[kind] = await api().packs(kind);
	renderPackRows(kind);
}

function renderPackRows(kind) {
	const box = $(kind === "shaderpacks" ? "sp-rows" : "rp-rows");
	const q = ($(kind === "shaderpacks" ? "sp-filter" : "rp-filter")?.value || "").trim().toLowerCase();
	const list = (packsCache[kind] || []).filter((p) => !q || (p.title + " " + p.description).toLowerCase().includes(q));
	if (!list.length) {
		box.innerHTML = `<div class="empty">No ${kind === "shaderpacks" ? "shader packs" : "resource packs"} installed yet. Click "+ Browse" or import a .zip file.</div>`;
		return;
	}
	const fmtSz = (b) => b ? (b >= 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB") : "Folder";
	box.innerHTML = list.map((p) => `<div class="mod-row ${p.enabled ? "" : "disabled"}">
		<div class="mod-icon">${modIconHtml(p.icon, kind === "shaderpacks" ? "i-sparkles" : "i-image")}</div>
		<div class="mod-info">
			<div class="mod-head-line">
				<span class="mod-name">${esc(p.title)}</span>
				<span class="mod-pill ${kind === "shaderpacks" ? "extra" : "local"}">${kind === "shaderpacks" ? "Shader" : "Pack"}</span>
			</div>
			<div class="mod-sub">${esc(p.description)}</div>
			<div class="mod-ver">${esc(fmtSz(p.size))}</div>
		</div>
		<div class="mod-acts">
			${p.is_dir ? "" : `<button class="pill-switch ${p.enabled ? "on" : ""}" data-pack-toggle="${esc(p.file)}"></button>`}
			<button class="rm-btn" title="Delete" data-pack-del="${esc(p.file)}"><svg viewBox="0 0 24 24"><use href="#i-trash"/></svg></button>
		</div>
	</div>`).join("");
	box.querySelectorAll("[data-pack-toggle]").forEach((b) => b.addEventListener("click", async () => {
		const on = !b.classList.contains("on");
		b.classList.toggle("on", on);
		await api().toggle_pack(kind, b.dataset.packToggle, on);
	}));
	box.querySelectorAll("[data-pack-del]").forEach((b) => b.addEventListener("click", async () => {
		await api().delete_pack(kind, b.dataset.packDel);
	}));
}
$("rp-filter").addEventListener("input", () => renderPackRows("resourcepacks"));
$("sp-filter").addEventListener("input", () => renderPackRows("shaderpacks"));
$("rp-browse").addEventListener("click", () => { setExploreType("resourcepack"); show("explore"); });
$("sp-browse").addEventListener("click", () => { setExploreType("shader"); show("explore"); });
$("rp-import").addEventListener("click", async () => {
	const r = await api().pick_packs("resourcepacks");
	if (r && r.count > 0) toast(`Imported ${r.count} resource pack(s)`);
});
$("sp-import").addEventListener("click", async () => {
	const r = await api().pick_packs("shaderpacks");
	if (r && r.count > 0) toast(`Imported ${r.count} shader pack(s)`);
});

async function loadWorlds() {
	const box = $("worlds-list");
	box.innerHTML = '<div class="empty">Loading worlds…</div>';
	const list = await api().worlds();
	if (!list.length) {
		box.innerHTML = '<div class="empty">No singleplayer worlds saved in ~/.nimbusclient/game/saves yet.</div>';
		return;
	}
	const fmt = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
	box.innerHTML = list.map((w) => `<div class="world-row">
		${w.icon ? `<img src="${w.icon}" alt="">` : `<div class="noicon">${esc((w.name || "W")[0].toUpperCase())}</div>`}
		<div class="mod-info">
			<div class="mod-name">${esc(w.name)}</div>
			<div class="mod-ver">Last played ${esc(fmt(w.time))}</div>
		</div>
		<div class="world-acts">
			<button class="pill-green sm" data-play-world="${esc(w.folder || w.name)}" title="Launch straight into this world"><svg viewBox="0 0 24 24"><use href="#i-play"/></svg>Play</button>
			<button class="pill-soft sm" data-backup-world="${esc(w.folder || w.name)}" title="Save .zip backup"><svg viewBox="0 0 24 24"><use href="#i-archive"/></svg>Backup</button>
			<button class="pill-soft sm" onclick="api().open_folder('saves')" title="Open saves folder"><svg viewBox="0 0 24 24"><use href="#i-folder"/></svg></button>
		</div>
	</div>`).join("");
	box.querySelectorAll("[data-play-world]").forEach((b) => b.addEventListener("click", async () => {
		if (S.busy || S.running) { toast("The game is already running"); return; }
		if (await api().play_world(b.dataset.playWorld)) {
			show("home"); S.busy = true; onPhase("Preparing");
			toast("Launching world: " + b.dataset.playWorld);
		}
	}));
	box.querySelectorAll("[data-backup-world]").forEach((b) => b.addEventListener("click", async () => {
		const orig = b.innerHTML;
		b.disabled = true;
		b.textContent = "Zipping…";
		const res = await api().backup_world(b.dataset.backupWorld);
		b.disabled = false;
		b.innerHTML = orig;
		if (res && res.ok) toast(`Backup saved: ${res.file}`);
		else toast((res && res.error) || "Backup failed");
	}));
}

$("update-mods").addEventListener("click", async () => {
	if (!modsVersion) return;
	await api().update_mods(modsVersion);
	toast("Checking for mod updates…");
	toggleConsole(true);
});
$("open-mods").addEventListener("click", () => api().open_folder("mods", modsVersion));

// ------------------------------------------------------------------ EXPLORE MODRINTH (Lunar Screenshot 4)
function renderExploreCats() {
	const cats = EXPLORE_CATS[exploreType] || EXPLORE_CATS.mod;
	const box = $("explore-cats");
	box.innerHTML = cats.map(([id, label]) =>
		`<button class="cat-pill ${exploreCategory === id ? "active" : ""}" data-cat="${esc(id)}">${esc(label)}</button>`).join("");
	box.querySelectorAll(".cat-pill").forEach((pill) => pill.addEventListener("click", () => {
		const cat = pill.dataset.cat;
		exploreCategory = exploreCategory === cat ? "" : cat;
		box.querySelectorAll(".cat-pill").forEach((x) => x.classList.toggle("active", x.dataset.cat === exploreCategory));
		$("clear-cat").style.display = exploreCategory ? "inline" : "none";
		doSearch();
	}));
}

function setExploreType(type) {
	exploreType = ["mod", "resourcepack", "shader"].includes(type) ? type : "mod";
	exploreCategory = "";
	$("explore-type").value = exploreType;
	$("clear-cat").style.display = "none";
	const meta = {
		mod: { ph: "Search Fabric mods on Modrinth…", src: "Modrinth · Fabric" },
		resourcepack: { ph: "Search Resource Packs on Modrinth…", src: "Modrinth · Resource Packs" },
		shader: { ph: "Search Iris Shaders on Modrinth…", src: "Modrinth · Iris Shaders" },
	}[exploreType];
	$("search").placeholder = meta.ph;
	$("explore-source-label").textContent = meta.src;
	renderExploreCats();
}

function syncExploreVersion() {
	if (!modsVersion && S && S.nimbus_versions.length) modsVersion = S.nimbus_versions[0];
	if (modsVersion) $("explore-version").value = modsVersion;
	if (!modsCache && modsVersion) loadMods();
	renderExploreCats();
}

let searchTimer = null;
$("search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(doSearch, 300); });
$("explore-type").addEventListener("change", (e) => { setExploreType(e.target.value); doSearch(); });
$("explore-sort").addEventListener("change", doSearch);
$("explore-version").addEventListener("change", async (e) => {
	modsVersion = e.target.value;
	$("mods-version").value = modsVersion;
	await loadMods();
	doSearch();
});

$("clear-cat").addEventListener("click", () => {
	exploreCategory = "";
	document.querySelectorAll("#explore-cats .cat-pill").forEach((x) => x.classList.remove("active"));
	$("clear-cat").style.display = "none";
	doSearch();
});

async function doSearch() {
	if (!modsVersion) return;
	const seq = ++searchSeq;
	const q = $("search").value.trim();
	const sort = $("explore-sort").value;
	const type = exploreType;
	const mcLabel = targetBaseMc(modsVersion);
	const box = $("results");
	const kindLabel = type === "resourcepack" ? "resource packs" : type === "shader" ? "shader packs" : "Fabric mods";
	box.innerHTML = `<div class="empty">Loading ${kindLabel} from Modrinth…</div>`;
	const hits = await api().search(q, modsVersion, exploreCategory, sort, type);
	if (seq !== searchSeq) return;
	if (!hits.length) {
		box.innerHTML = `<div class="empty">No ${kindLabel} found for Minecraft ${esc(mcLabel)}.</div>`;
		return;
	}
	const badgeTag = type === "resourcepack" ? "Pack" : type === "shader" ? "Iris Shader" : "Fabric";
	const fallbackIco = type === "resourcepack" ? "i-image" : type === "shader" ? "i-sparkles" : "i-puzzle";
	box.innerHTML = hits.map((h) => {
		const done = type === "mod" && installedIds.has(h.id);
		const cats = (h.categories || []).slice(0, 2).map((c) => `<span class="exp-tag">${esc(c)}</span>`).join("");
		const ago = timeAgo(h.date_modified);
		return `<div class="exp-row">
			<div class="mod-icon lg">${modIconHtml(h.icon, fallbackIco)}</div>
			<div class="exp-main">
				<div class="mod-head-line"><span class="mod-name">${esc(h.title)}</span></div>
				<div class="exp-desc">${esc(h.description)}</div>
				<div class="exp-meta">
					<span>by ${esc(h.author)}</span>
					<span class="exp-tag">${badgeTag}</span>
					${cats}
				</div>
			</div>
			<div class="exp-side">
				<div class="exp-stats">↓ ${esc(fmtDownloads(h.downloads))}${ago ? " · " + esc(ago) : ""}</div>
				<div class="exp-btns">
					<button class="exp-view" data-slug="${esc(h.slug)}" data-ptype="${esc(type)}"><svg viewBox="0 0 24 24"><use href="#i-eye"/></svg>View</button>
					<button class="exp-install ${done ? "done" : ""}" data-id="${esc(h.id)}" data-title="${esc(h.title)}" data-icon="${esc(h.icon)}" data-ptype="${esc(type)}">
						${done ? "✓ Installed" : '<svg viewBox="0 0 24 24"><use href="#i-download"/></svg>Install'}
					</button>
				</div>
			</div>
		</div>`;
	}).join("");

	box.querySelectorAll(".exp-view").forEach((b) => b.addEventListener("click", () => {
		if (b.dataset.slug) api().open_url(`https://modrinth.com/${b.dataset.ptype || "mod"}/${b.dataset.slug}`);
	}));
	box.querySelectorAll(".exp-install:not(.done)").forEach((b) => b.addEventListener("click", async () => {
		b.textContent = "Installing…";
		b.classList.add("done");
		if (b.dataset.ptype === "mod") {
			await api().install(b.dataset.id, modsVersion, b.dataset.title, b.dataset.icon);
		} else {
			await api().install_pack(b.dataset.id, modsVersion, b.dataset.ptype, b.dataset.title);
			if (b.dataset.ptype === "shader") toast("Installing shader… Make sure Iris Shaders is enabled in Extras!");
		}
	}));
}

// ------------------------------------------------------------------ WHAT'S NEW
const CHANGELOG = { version: "1.0.16", items: [
	["Windows Build Metadata & SHA-256 Verification", "Embedded full Windows PE version metadata, disabled UPX packing to reduce false-positive flags, added SHA256SUMS.txt, and wired Authenticode signing support into the release pipeline."],
	["Native Linux Mint / Ubuntu Support (.deb)", "Full cross-platform Linux Mint & Ubuntu release with native GTK3/WebKit2 UI, automatic Linux Java runtimes, LWJGL Linux natives, desktop menu icon, and 1-click .deb installer."],
	["Classic Vanilla 1.8.9 Support", "Play Minecraft 1.8.9 (Vanilla, Java 8) straight from NimbusLauncher with its own isolated game directory (~/.nimbusclient/vanilla/1.8.9) and automatic server list copy."],
	["Lunar-Style Sidebar Rail Icons", "New crisp duotone-to-solid white vector icons on the left rail with subtle dark rounded hover tiles and zero distracting bars."],
] };

function openWhatsNew() {
	$("wn-version").textContent = "Nimbus Client · " + CHANGELOG.version;
	$("wn-list").innerHTML = CHANGELOG.items.map(([t, d]) => `<li><span class="dot"></span><div><b>${esc(t)}</b>${esc(d)}</div></li>`).join("");
	$("whatsnew").classList.add("open");
}
function syncUnreadDots() {
	const unread = S && S.seen_changelog !== CHANGELOG.version;
	$("tb-wn-dot").classList.toggle("show", !!unread);
	$("card-wn-dot").classList.toggle("show", !!unread);
	$("feat-wn-ver").textContent = "v" + CHANGELOG.version;
}
function maybeWhatsNew() {
	syncUnreadDots();
	if (!S || S.seen_changelog === CHANGELOG.version) return;
	openWhatsNew();
}
$("wn-ok").addEventListener("click", async () => {
	$("whatsnew").classList.remove("open");
	if (S) S.seen_changelog = CHANGELOG.version;
	syncUnreadDots();
	await api().set("seen_changelog", CHANGELOG.version);
});
$("tb-whatsnew").addEventListener("click", openWhatsNew);
$("card-whatsnew").addEventListener("click", openWhatsNew);

// ------------------------------------------------------------------ ACCOUNTS
function avatarColor(name) {
	let h = 0;
	for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360;
	return `linear-gradient(135deg, hsl(${h} 72% 52%), hsl(${(h + 45) % 360} 68% 42%))`;
}
function renderAccounts() {
	const list = S.accounts || [S.username];
	const avUrl = S.avatar && S.avatar.url ? S.avatar.url : "";
	$("account-list").innerHTML = list.map((n) => {
		const isCur = n === S.username;
		const letter = esc(n[0].toUpperCase());
		const avInner = isCur && avUrl
			? `<img src="${esc(avUrl)}" alt="" onerror="this.parentElement.textContent='${letter}'">`
			: letter;
		return `<div class="am-row ${isCur ? "current" : ""}" data-name="${esc(n)}">
			<div class="avatar" style="background:${avatarColor(n)}">${avInner}</div>
			<span class="nm">${esc(n)}</span>
			${isCur ? '<span class="tick">ACTIVE</span>' : `<button class="rm" data-rm="${esc(n)}" title="Remove">✕</button>`}
		</div>`;
	}).join("");
	document.querySelectorAll(".am-row").forEach((r) => r.addEventListener("click", async (e) => {
		if (e.target.dataset.rm) {
			await api().remove_account(e.target.dataset.rm);
			refresh();
			return;
		}
		if (r.dataset.name === S.username) return;
		if (S.running) { toast("Close the game first"); return; }
		await api().set("username", r.dataset.name);
		$("account-wrap").classList.remove("open");
		refresh();
		toast("Playing as " + r.dataset.name);
	}));
}
$("account").addEventListener("click", (e) => { e.stopPropagation(); $("account-wrap").classList.toggle("open"); });
$("greet-account").addEventListener("click", (e) => { e.stopPropagation(); $("account-wrap").classList.toggle("open"); });
$("account-menu").addEventListener("click", (e) => e.stopPropagation());
document.addEventListener("click", () => $("account-wrap").classList.remove("open"));
async function addAccount() {
	const v = $("account-new").value.trim();
	if (!/^[A-Za-z0-9_]{3,16}$/.test(v)) { toast("Nickname: 3–16 letters, digits or _"); return; }
	if (S.running) { toast("Close the game first"); return; }
	await api().set("username", v);
	$("account-new").value = "";
	refresh();
	toast("Playing as " + v);
}
$("account-add").addEventListener("click", addAccount);
$("account-new").addEventListener("keydown", (e) => { if (e.key === "Enter") addAccount(); });

// ------------------------------------------------------------------ SETTINGS, SKIN CHANGER & PROXY
function renderSettings() {
	if (document.activeElement !== $("username")) $("username").value = S.username;
	if (document.activeElement !== $("jvm")) $("jvm").value = S.jvm_args;
	$("resolution-select").value = S.resolution || "default";
	$("gc-preset").value = S.gc_preset || "default";
	const ram = $("ram");
	ram.max = Math.max(2048, Math.floor(S.max_ram * 0.75 / 512) * 512);
	ram.value = S.ram;
	$("ram-value").textContent = (S.ram / 1024).toFixed(S.ram % 1024 ? 1 : 0) + " GB";
	document.querySelectorAll(".pill-switch[data-key]").forEach((sw) => sw.classList.toggle("on", !!S[sw.dataset.key]));
	const avUrl = S.avatar && S.avatar.url ? S.avatar.url : "";
	renderAvatarEl($("skin-preview-av"), S.username || "G", avUrl);
}

async function loadSkinConfig() {
	if (!api().skin_config) return;
	const sc = await api().skin_config();
	applySkinUi(sc);
}

function applySkinUi(sc) {
	if (!sc) return;
	$("skin-source").value = sc.source || "Account";
	$("skin-player-row").style.display = sc.source === "Player" ? "flex" : "none";
	$("skin-file-row").style.display = sc.source === "File" ? "flex" : "none";
	if (document.activeElement !== $("skin-player-input")) $("skin-player-input").value = sc.player || "";
	const files = sc.files || [];
	$("skin-file-select").innerHTML = files.length
		? files.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("")
		: '<option value="">No PNGs yet — click PNG to upload</option>';
	if (sc.file && files.includes(sc.file)) $("skin-file-select").value = sc.file;
	const avUrl = sc.avatar && sc.avatar.url ? sc.avatar.url : "";
	renderAvatarEl($("skin-preview-av"), (S && S.username) || "G", avUrl);
}

$("skin-source").addEventListener("change", async (e) => {
	const src = e.target.value;
	$("skin-player-row").style.display = src === "Player" ? "flex" : "none";
	$("skin-file-row").style.display = src === "File" ? "flex" : "none";
	if (src === "Account") {
		const r = await api().set_skin("Account", "", "", "Auto");
		if (r && r.ok) { applySkinUi(r.skin); await refresh(); toast("Using account skin"); }
	} else if (src === "File") {
		const fn = $("skin-file-select").value;
		if (fn) {
			const r = await api().set_skin("File", "", fn, "Auto");
			if (r && r.ok) { applySkinUi(r.skin); await refresh(); toast("Skin switched to " + fn); }
		}
	}
});
$("skin-apply-btn").addEventListener("click", async () => {
	const pname = $("skin-player-input").value.trim();
	if (!pname) { toast("Enter a premium Minecraft username"); return; }
	$("skin-apply-btn").textContent = "…";
	const r = await api().set_skin("Player", pname, "", "Auto");
	$("skin-apply-btn").textContent = "Apply";
	if (r && r.ok) { applySkinUi(r.skin); await refresh(); toast(`Wearing ${r.skin.player || pname}'s skin`); }
	else toast((r && r.error) || "Could not load skin");
});
$("skin-player-input").addEventListener("keydown", (e) => { if (e.key === "Enter") $("skin-apply-btn").click(); });
$("skin-file-select").addEventListener("change", async (e) => {
	const fn = e.target.value;
	if (!fn) return;
	const r = await api().set_skin("File", "", fn, "Auto");
	if (r && r.ok) { applySkinUi(r.skin); await refresh(); toast("Wearing " + fn); }
});
$("skin-upload-btn").addEventListener("click", async () => {
	const r = await api().pick_skin_file();
	if (!r || r.cancelled) return;
	if (r.ok) { applySkinUi(r.skin); await refresh(); toast("Custom PNG skin applied"); }
	else toast(r.error || "Invalid skin PNG");
});

$("resolution-select").addEventListener("change", async (e) => {
	await api().set("resolution", e.target.value);
	if (S) S.resolution = e.target.value;
	toast("Startup window size saved");
});
$("gc-preset").addEventListener("change", async (e) => {
	await api().set("gc_preset", e.target.value);
	if (S) S.gc_preset = e.target.value;
	toast("JVM GC preset saved");
});
$("check-update-btn").addEventListener("click", async () => {
	const btn = $("check-update-btn");
	btn.disabled = true;
	const orig = btn.innerHTML;
	btn.textContent = "Checking…";
	try {
		const v = await api().version();
		const up = await api().check_update();
		if (!up) {
			toast(`Launcher is up to date (v${v.version})`);
		} else {
			$("up-version").textContent = `Nimbus Launcher ${v.version} → ${up.version}`;
			$("updating").classList.add("open");
			const err = await api().run_update();
			$("updating").classList.remove("open");
			if (err) toast("Update failed: " + err);
		}
	} finally {
		btn.disabled = false;
		btn.innerHTML = orig;
	}
});

$("username").addEventListener("change", async (e) => {
	const v = e.target.value.trim();
	if (!/^[A-Za-z0-9_]{3,16}$/.test(v)) { toast("Nickname: 3–16 letters, digits or _"); e.target.value = S.username; return; }
	await api().set("username", v);
	refresh();
	toast("Nickname saved");
});
$("jvm").addEventListener("change", async (e) => {
	await api().set("jvm_args", e.target.value);
	toast(S && S.running ? "JVM arguments saved — applies on next launch" : "JVM arguments saved");
});
$("ram").addEventListener("input", (e) => {
	$("ram-value").textContent = (e.target.value / 1024).toFixed(e.target.value % 1024 ? 1 : 0) + " GB";
});
$("ram").addEventListener("change", async (e) => {
	await api().set("ram", parseInt(e.target.value, 10));
	refresh();
	toast(S && S.running ? "Memory saved — applies on next launch" : "Memory saved");
});
document.querySelectorAll(".pill-switch[data-key]").forEach((sw) => sw.addEventListener("click", async () => {
	await api().set(sw.dataset.key, !sw.classList.contains("on"));
	refresh();
}));
$("reimport").addEventListener("click", async () => { await api().reimport(); toast("Importing settings from .minecraft…"); });

let proxyReady = false, proxyLabel = "";
async function loadProxy() {
	const p = await api().proxy();
	proxyReady = !!p.ready;
	proxyLabel = p.ready ? `${p.type} ${p.host}:${p.port}` : "";
	const set = (id, v) => { if (document.activeElement !== $(id)) $(id).value = v; };
	$("proxy-type").value = p.type;
	set("proxy-host", p.host); set("proxy-port", p.port); set("proxy-user", p.user); set("proxy-pass", p.pass);
	$("proxy-always").classList.toggle("on", !!p.always);
	$("feat-proxy-pill").textContent = p.ready ? (p.always ? "Proxy: Always On" : "Proxy: Ready") : "Proxy: Off";
	return p;
}
async function saveProxy() {
	const p = await api().set_proxy({
		type: $("proxy-type").value, host: $("proxy-host").value, port: $("proxy-port").value.replace(/\D/g, ""),
		user: $("proxy-user").value, pass: $("proxy-pass").value, always: $("proxy-always").classList.contains("on"),
	});
	proxyReady = !!p.ready;
	proxyLabel = p.ready ? `${p.type} ${p.host}:${p.port}` : "";
	$("feat-proxy-pill").textContent = p.ready ? (p.always ? "Proxy: Always On" : "Proxy: Ready") : "Proxy: Off";
	if (S && S.running) toast("Saved — applies on next launch"); else toast("Proxy saved");
}
["proxy-type", "proxy-host", "proxy-port", "proxy-user", "proxy-pass"].forEach((id) => $(id).addEventListener("change", saveProxy));
$("proxy-always").addEventListener("click", () => { $("proxy-always").classList.toggle("on"); saveProxy(); });
$("proxy-test").addEventListener("click", async () => {
	await saveProxy();
	$("proxy-result").textContent = "Testing…";
	$("proxy-result").className = "hint inline-hint";
	const msg = await api().test_proxy();
	$("proxy-result").textContent = msg;
	$("proxy-result").className = "hint inline-hint " + (msg.startsWith("Works") ? "ok" : "bad");
});

// ------------------------------------------------------------------ SCREENSHOTS GALLERY
let shots = [], shotIndex = -1;
async function loadShots() {
	$("shots").innerHTML = '<div class="empty">Loading screenshots…</div>';
	shots = await api().screenshots();
	const when = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
	$("shots").innerHTML = shots.length ? shots.map((s, i) => `<div class="shot" data-i="${i}">
		${s.thumb ? `<img src="${s.thumb}" loading="lazy" alt="">` : ""}<div class="meta">${esc(when(s.time))}</div></div>`).join("")
		: '<div class="empty">No screenshots yet. Press F2 in game to capture one.</div>';
	document.querySelectorAll(".shot").forEach((el) => el.addEventListener("click", () => openShot(+el.dataset.i)));
}
async function openShot(i) {
	if (i < 0 || i >= shots.length) return;
	shotIndex = i;
	$("lb-name").textContent = shots[i].name;
	$("lb-img").src = shots[i].thumb;
	$("lightbox").classList.add("open");
	const full = await api().screenshot_full(shots[i].name);
	if (shotIndex === i && full) $("lb-img").src = full;
}
function closeShot() { $("lightbox").classList.remove("open"); $("lb-img").src = ""; shotIndex = -1; }
$("lb-close").addEventListener("click", closeShot);
$("lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox") closeShot(); });
$("lb-prev").addEventListener("click", () => openShot(shotIndex - 1));
$("lb-next").addEventListener("click", () => openShot(shotIndex + 1));
$("lb-open").addEventListener("click", () => api().screenshot_open(shots[shotIndex].name));
$("lb-copy").addEventListener("click", async () => toast(await api().screenshot_copy(shots[shotIndex].name) ? "Copied to clipboard" : "Could not copy"));
$("lb-del").addEventListener("click", async () => {
	const name = shots[shotIndex].name;
	if (await api().screenshot_delete(name)) { toast("Moved to Recycle Bin"); closeShot(); loadShots(); }
	else toast("Could not delete");
});
document.addEventListener("keydown", (e) => {
	if (shotIndex < 0) return;
	if (e.key === "Escape") closeShot();
	if (e.key === "ArrowLeft") openShot(shotIndex - 1);
	if (e.key === "ArrowRight") openShot(shotIndex + 1);
});

// ------------------------------------------------------------------ SERVERS (Pinned ★ + Lazy Ping)
let serverCache = [];
const statusCache = {};
function stripCodes(s) { return String(s || "").replace(/§./g, ""); }

function sortWithPinned(list) {
	const pins = (S && S.pinned_servers) || [];
	if (!pins.length) return list;
	const idx = new Map(pins.map((ip, i) => [String(ip).toLowerCase(), i]));
	return [...list].sort((a, b) => {
		const ia = idx.has(a.ip.toLowerCase()) ? idx.get(a.ip.toLowerCase()) : 999999;
		const ib = idx.has(b.ip.toLowerCase()) ? idx.get(b.ip.toLowerCase()) : 999999;
		return ia - ib;
	});
}

async function loadHomeServers() {
	const raw = await api().servers();
	const all = sortWithPinned(raw);
	const pins = new Set(((S && S.pinned_servers) || []).map((x) => String(x).toLowerCase()));
	const bar = $("home-server-bar");
	if (!bar) return;
	if (!all.length) {
		bar.innerHTML = '<span class="strip-empty">Add servers in game for 1-click launch</span>';
		return;
	}
	const maxIcons = all.length > 6 ? 5 : 6;
	const shown = all.slice(0, maxIcons);
	bar.innerHTML = shown.map((s) => {
		const isPin = pins.has(s.ip.toLowerCase());
		return `<button class="srv-orb ${isPin ? "pinned" : ""}" data-ip="${esc(s.ip)}" title="${isPin ? "★ " : ""}Join ${esc(stripCodes(s.name))} (${esc(s.ip)})">
			${s.icon ? `<img src="data:image/png;base64,${esc(s.icon)}" alt="">` : esc(stripCodes(s.name)[0] || "S")}
		</button>`;
	}).join("") + (all.length > 6
		? `<button class="srv-orb more" data-goto="servers" title="All ${all.length} servers">+${all.length - maxIcons}</button>`
		: "");

	bar.querySelectorAll(".srv-orb[data-ip]").forEach((b) => b.addEventListener("click", async () => {
		if (S.busy || S.running) { toast("The game is already running"); return; }
		if (await api().join(b.dataset.ip, false)) { S.busy = true; onPhase("Preparing"); toast("Joining " + b.dataset.ip); }
	}));
	bar.querySelectorAll(".srv-orb[data-goto]").forEach((b) => b.addEventListener("click", () => show("servers")));
}

async function loadServers(forcePing = false) {
	$("servers-version").textContent = versionLabel(S.version);
	await loadProxy();
	serverCache = await api().servers();
	renderServers(forcePing);
}

function renderServers(forcePing = false) {
	const q = $("server-search").value.trim().toLowerCase();
	const pins = new Set(((S && S.pinned_servers) || []).map((x) => String(x).toLowerCase()));
	const filtered = serverCache.filter((s) => !q || stripCodes(s.name).toLowerCase().includes(q) || s.ip.toLowerCase().includes(q));
	const list = sortWithPinned(filtered);
	$("servers").innerHTML = list.length ? list.map((s) => {
		const isPin = pins.has(s.ip.toLowerCase());
		return `<div class="server">
			${s.icon ? `<img src="data:image/png;base64,${esc(s.icon)}" alt="">` : `<div class="noicon">${esc(stripCodes(s.name)[0] || "?")}</div>`}
			<div class="grow"><div class="mod-name">${esc(stripCodes(s.name))}</div><div class="ip">${esc(s.ip)}</div></div>
			<div class="srv-status" data-status="${esc(s.ip)}"></div>
			<div class="actions">
				<button class="pin-btn ${isPin ? "pinned" : ""}" data-pin-ip="${esc(s.ip)}" title="${isPin ? "Unpin from Launchpad bar" : "Pin to Launchpad bar"}">
					<svg viewBox="0 0 24 24"><use href="#i-star"/></svg>
				</button>
				<button class="via-proxy" data-ip="${esc(s.ip)}" ${proxyReady && isNimbus() ? "" : "disabled"}
					title="${proxyReady ? "Join via proxy (" + esc(proxyLabel) + ")" : "Set up a proxy in Settings first"}">
					<svg viewBox="0 0 24 24"><use href="#i-globe"/></svg>
				</button>
				<button class="play" data-ip="${esc(s.ip)}">PLAY</button>
			</div>
		</div>`;
	}).join("") : '<div class="empty">No servers found. Add servers in Multiplayer inside the game.</div>';

	fillStatus(forcePing);
	document.querySelectorAll(".pin-btn[data-pin-ip]").forEach((b) => b.addEventListener("click", async () => {
		const updated = await api().toggle_pin_server(b.dataset.pinIp);
		if (S) S.pinned_servers = updated || [];
		renderServers(false);
		loadHomeServers();
		toast(S.pinned_servers.includes(b.dataset.pinIp.toLowerCase()) ? "Pinned to Launchpad bar" : "Unpinned server");
	}));
	const joinWith = (sel, viaProxy) => document.querySelectorAll(sel).forEach((b) => b.addEventListener("click", async () => {
		if (S.busy || S.running) { toast("The game is already running"); return; }
		const ok = await api().join(b.dataset.ip, viaProxy);
		if (ok) { show("home"); S.busy = true; onPhase("Preparing"); toast((viaProxy ? "Joining via proxy: " : "Joining ") + b.dataset.ip); }
		else if (viaProxy) toast("Proxy join needs a Nimbus version and a configured proxy");
	}));
	joinWith("#servers .play", false);
	joinWith("#servers .via-proxy", true);
}
$("server-search").addEventListener("input", () => renderServers(false));
$("refresh-servers").addEventListener("click", () => {
	Object.keys(statusCache).forEach((k) => delete statusCache[k]);
	loadServers(true);
	toast("Refreshing server pings…");
});

function drawServerStatus(el, st) {
	if (!st) { el.textContent = ""; return; }
	if (!st.online) { el.innerHTML = '<span class="off">offline</span>'; return; }
	const cls = st.ms < 80 ? "good" : st.ms < 200 ? "mid" : "bad";
	el.innerHTML = `<b>${st.players}/${st.max}</b><span class="${cls}">${st.ms} ms</span>`;
}

function fillStatus(force = false) {
	if (srvObserver) { srvObserver.disconnect(); srvObserver = null; }
	const els = Array.from(document.querySelectorAll("#servers [data-status]"));
	const pendingQueue = new Set();
	const inFlight = new Set();
	let flushTimer = null;

	const flush = async () => {
		const batchIps = [];
		for (const ip of pendingQueue) {
			if (!inFlight.has(ip)) {
				batchIps.push(ip);
				inFlight.add(ip);
				pendingQueue.delete(ip);
				if (batchIps.length >= 16) break;
			}
		}
		if (!batchIps.length) return;
		const res = api().server_statuses ? await api().server_statuses(batchIps, force) : {};
		const now = Date.now();
		for (const ip of batchIps) {
			inFlight.delete(ip);
			if (ip in res) statusCache[ip] = { st: res[ip], at: now };
		}
		document.querySelectorAll("#servers [data-status]").forEach((el) => {
			const hit = statusCache[el.dataset.status];
			if (hit) drawServerStatus(el, hit.st);
		});
		if (pendingQueue.size > 0) flush();
	};

	const queueIp = (ip) => {
		if (!ip || inFlight.has(ip)) return;
		pendingQueue.add(ip);
		clearTimeout(flushTimer);
		flushTimer = setTimeout(flush, 60);
	};

	if (typeof IntersectionObserver !== "undefined") {
		srvObserver = new IntersectionObserver((entries) => {
			for (const entry of entries) {
				if (!entry.isIntersecting) continue;
				const el = entry.target;
				srvObserver.unobserve(el);
				const ip = el.dataset.status;
				const hit = statusCache[ip];
				if (!force && hit && Date.now() - hit.at < 60000) {
					drawServerStatus(el, hit.st);
				} else {
					el.innerHTML = '<span class="dim">…</span>';
					queueIp(ip);
				}
			}
		}, { rootMargin: "240px 0px" });

		for (const el of els) {
			const ip = el.dataset.status;
			const hit = statusCache[ip];
			if (!force && hit && Date.now() - hit.at < 60000) {
				drawServerStatus(el, hit.st);
			} else {
				el.innerHTML = '<span class="dim">…</span>';
				srvObserver.observe(el);
			}
		}
	} else {
		for (const el of els) {
			el.innerHTML = '<span class="dim">…</span>';
			queueIp(el.dataset.status);
		}
	}
}

// ------------------------------------------------------------------ SELF-UPDATE & BOOT
async function selfUpdate() {
	const v = await api().version();
	$("launcher-version").textContent = "Launcher v" + v.version + (v.source ? " · GitHub Auto-Update" : "");
	const up = await api().check_update();
	if (!up) return false;
	$("up-version").textContent = `Nimbus Launcher ${v.version} → ${up.version}`;
	$("updating").classList.add("open");
	const err = await api().run_update();
	$("updating").classList.remove("open");
	if (err) toast("Update failed: " + err);
	return false;
}
window.onUpdateProgress = (done, total) => {
	const pct = total ? Math.round(done / total * 100) : 0;
	$("up-fill").style.width = pct + "%";
	$("up-text").textContent = total ? `Downloading… ${(done / 1048576).toFixed(1)} / ${(total / 1048576).toFixed(1)} MB` : "Downloading…";
};

window.addEventListener("pywebviewready", async () => {
	api().focus_page();
	await refresh();
	if (await selfUpdate()) return;
	loadHomeServers();
	loadHomeShotsPreview();
	loadProxyBadge();
	maybeWhatsNew();
});
