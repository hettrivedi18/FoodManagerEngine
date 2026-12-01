// MISE kitchen command center
// Talks to the Flask relay (/api/...), which calls the MCP server tools.
// Sous, the assistant, writes its messages from that live data: no hidden text.

const state = {
    inventory: [],   // from /api/inventory
    waste: [],       // from /api/waste-risk
    plan: [],        // from /api/recommend for the chosen date
    planDate: null,  // "YYYY-MM-DD"
};

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const DAY_MS = 86400000;
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];

// ---------- Small helpers ----------
const $ = (id) => document.getElementById(id);

function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toISO(d) {
    const local = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 10);
}

function fromISO(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
}

function prettyDate(iso) {
    return fromISO(iso).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function daysUntil(iso) {
    const today = fromISO(toISO(new Date()));
    return Math.round((fromISO(iso) - today) / DAY_MS);
}

function nextWeekday(dayIndex) {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    while (d.getDay() !== dayIndex) d.setDate(d.getDate() + 1);
    return toISO(d);
}

function unitOf(name) {
    const item = state.inventory.find((i) => i.name === name);
    return item ? item.unit : "";
}

const fmt = (n) => Number(n).toLocaleString(undefined, { maximumFractionDigits: 1 });

async function getJSON(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`${url} returned ${res.status}`);
    return res.json();
}

// ---------- Clock and engine status ----------
function tickClock() {
    $("clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function setLink(ok) {
    const el = $("link-state");
    el.className = "link-state " + (ok ? "ok" : "down");
    el.lastChild.textContent = ok ? "Engine online" : "Engine offline";
}

// ---------- Sous: the assistant feed ----------
function say(html, kind = "sous") {
    const li = document.createElement("li");
    li.className = kind;
    $("feed").appendChild(li);

    const finish = () => {
        li.innerHTML = html;
        $("feed").scrollTop = $("feed").scrollHeight;
    };
    if (reduceMotion || kind === "you") return finish();

    // Type the plain text out, then swap in the formatted version.
    const plain = html.replace(/<[^>]+>/g, "");
    let i = 0;
    return new Promise((resolve) => {
        const timer = setInterval(() => {
            i += 2;
            li.textContent = plain.slice(0, i);
            $("feed").scrollTop = $("feed").scrollHeight;
            if (i >= plain.length) { clearInterval(timer); finish(); resolve(); }
        }, 14);
    });
}

const num = (value, unit = "") => `<span class="num">${fmt(value)}${unit ? " " + escapeHtml(unit) : ""}</span>`;

function greeting() {
    const h = new Date().getHours();
    return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

// ---------- Kitchen core rings ----------
// One ring per ingredient. Fill = share of the planned day's demand that
// current stock covers. Amber = not enough stock for that day.
function drawRings() {
    const svg = $("core-rings");
    const rows = state.plan;
    // Keep the innermost ring well clear of the center readout.
    const cx = 200, cy = 200, outer = 182, inner = 118;
    const gap = rows.length > 1 ? Math.min(30, (outer - inner) / (rows.length - 1)) : 0, width = Math.max(gap * 0.45, 8);

    let html = `<defs><linearGradient id="scanGrad" x1="0" x2="1">
        <stop offset="0" stop-color="#7fe7ff" stop-opacity="0"/><stop offset="1" stop-color="#7fe7ff" stop-opacity="0.8"/></linearGradient></defs>`;
    html += `<circle class="ring-tick" cx="${cx}" cy="${cy}" r="${outer + 14}" stroke-width="6"/>`;

    rows.forEach((row, i) => {
        const r = outer - i * gap;
        const circ = 2 * Math.PI * r;
        const demand = Math.max(row.predicted_quantity, 1);
        const cover = Math.min(row.current_quantity / demand, 1);
        const cls = row.recommended_order_qty > 0 ? "risk" : "ok";
        html += `<circle class="ring-track" cx="${cx}" cy="${cy}" r="${r}" stroke-width="${width}"/>`;
        html += `<circle class="ring-arc ${cls}" cx="${cx}" cy="${cy}" r="${r}" stroke-width="${width}"
                   stroke-dasharray="${circ}" stroke-dashoffset="${circ}" data-target="${circ * (1 - cover)}"
                   transform="rotate(-90 ${cx} ${cy})"><title>${escapeHtml(row.name)}: ${Math.round(cover * 100)}% covered</title></circle>`;
    });
    const scanR = outer + 14;
    html += `<path class="ring-scan" d="M ${cx} ${cy - scanR} A ${scanR} ${scanR} 0 0 1 ${cx + scanR} ${cy}"/>`;
    svg.innerHTML = html;

    // Animate arcs filling in on the next frame.
    requestAnimationFrame(() => {
        svg.querySelectorAll(".ring-arc").forEach((arc) => arc.setAttribute("stroke-dashoffset", arc.dataset.target));
    });

    const short = rows.filter((r) => r.recommended_order_qty > 0).length;
    $("core-count").textContent = short;
    $("core-caption").textContent = `of ${rows.length} items need ordering for ${prettyDate(state.planDate)}`;

    $("ring-legend").innerHTML = rows.map((row) => {
        const cover = Math.min(row.current_quantity / Math.max(row.predicted_quantity, 1), 1);
        const cls = row.recommended_order_qty > 0 ? "risk" : "";
        return `<li class="${cls}"><i></i><b>${escapeHtml(row.name)}</b><span>${Math.round(cover * 100)}% covered</span></li>`;
    }).join("");
}

// ---------- Forecast bars ----------
function drawBars() {
    const rows = state.plan;
    if (!rows.length) { $("bars").innerHTML = `<p class="empty">No items to forecast yet. Seed the database with python3 database.py.</p>`; return; }
    const max = Math.max(...rows.map((r) => Math.max(r.current_quantity, r.predicted_quantity)), 1);

    $("bars").innerHTML = rows.map((row) => {
        const unit = unitOf(row.name);
        const stockPct = (row.current_quantity / max) * 100;
        const demandPct = (row.predicted_quantity / max) * 100;
        const shortPct = (row.recommended_order_qty / max) * 100;
        const u = escapeHtml(unit);
        const figs = row.recommended_order_qty > 0
            ? `${fmt(row.predicted_quantity)} ${u} needed<br><span class="short">${fmt(row.recommended_order_qty)} ${u} short</span>`
            : `${fmt(row.predicted_quantity)} ${u} needed<br>${fmt(row.current_quantity)} ${u} on hand`;
        return `<div class="bar-row">
            <b>${escapeHtml(row.name)}</b>
            <div class="bar-track" aria-label="${escapeHtml(row.name)}: ${fmt(row.current_quantity)} ${escapeHtml(unit)} on hand, ${fmt(row.predicted_quantity)} predicted">
                <span class="bar-stock" style="width:${stockPct}%"></span>
                <span class="bar-short" style="left:${stockPct}%;width:${shortPct}%"></span>
                <span class="bar-demand" style="width:${demandPct}%"></span>
            </div>
            <span class="bar-figs">${figs}</span>
        </div>`;
    }).join("");
}

// ---------- Order plan ----------
function drawOrder() {
    const rows = state.plan;
    const toOrder = rows.filter((r) => r.recommended_order_qty > 0);
    $("order-note").textContent = `Recommended purchase for ${prettyDate(state.planDate)}, based on the forecast above.`;

    const total = $("order-total");
    total.textContent = toOrder.length ? `${toOrder.length} item${toOrder.length > 1 ? "s" : ""} to order` : "Fully stocked";
    total.className = "order-total" + (toOrder.length ? "" : " clear");

    $("order-body").innerHTML = rows.map((row) => {
        const unit = escapeHtml(unitOf(row.name));
        const qty = row.recommended_order_qty > 0
            ? `<span class="order-qty">${fmt(row.recommended_order_qty)} ${unit}</span>`
            : `<span class="order-qty zero">None</span>`;
        const note = row.is_waste_risk
            ? `<span class="tag risk">Expires soon: use first</span>`
            : `<span class="tag ok">Fresh</span>`;
        return `<tr><td>${escapeHtml(row.name)}</td><td>${fmt(row.current_quantity)} ${unit}</td>
                <td>${fmt(row.predicted_quantity)} ${unit}</td><td>${qty}</td><td>${note}</td></tr>`;
    }).join("");
}

// ---------- Stock grid ----------
function drawStock() {
    const riskIds = new Set(state.waste.map((w) => w.item_id));
    $("stock-grid").innerHTML = state.inventory.map((item) => {
        const risk = riskIds.has(item.item_id);
        let expiry = "Doesn't expire";
        let pct = 100;
        if (item.expiry_date) {
            const d = daysUntil(item.expiry_date);
            pct = Math.max(0, Math.min(100, (d / 14) * 100));
            expiry = d < 0 ? `Expired ${-d} day${d === -1 ? "" : "s"} ago`
                   : d === 0 ? "Expires today"
                   : d === 1 ? "Expires tomorrow"
                   : `Expires in ${d} days`;
        }
        return `<article class="stock-item ${risk ? "risk" : ""}">
            <h3>${escapeHtml(item.name)}</h3>
            <p class="stock-qty"><b>${fmt(item.quantity)}</b> ${escapeHtml(item.unit)}</p>
            <div class="expiry-bar"><i style="width:${pct}%"></i></div>
            <p class="expiry-text">${expiry}</p>
        </article>`;
    }).join("") || `<p class="empty">No stock recorded yet.</p>`;
}

// ---------- Data loading ----------
async function loadPlan(iso) {
    state.planDate = iso;
    $("plan-date").value = iso;
    state.plan = await getJSON(`/api/recommend?date=${iso}`);
    drawRings();
    drawBars();
    drawOrder();
}

async function boot() {
    tickClock();
    setInterval(tickClock, 15000);
    try {
        [state.inventory, state.waste] = await Promise.all([getJSON("/api/inventory"), getJSON("/api/waste-risk")]);
        setLink(true);
        drawStock();
        await loadPlan(nextWeekday(6)); // default: plan for the coming Saturday
        await briefing();
    } catch (err) {
        setLink(false);
        say("I can't reach the engine. Start it with <b>python3 server.py</b> in another terminal, then reload this page.", "sous error");
        console.error(err);
    }
}

// Opening briefing, written from the live data.
async function briefing() {
    sous(true);
    await say(`${greeting()}, chef. I'm tracking ${num(state.inventory.length)} ingredients.`);
    await answerWaste();
    await answerOrder(state.planDate);
    sous(false);
}

function sous(thinking) {
    document.querySelector(".sous-panel").classList.toggle("thinking", thinking);
}

// ---------- Sous answers ----------
function answerWaste() {
    if (!state.waste.length) return say("Nothing expires in the next 3 days.");
    const parts = state.waste.map((w) => {
        const d = daysUntil(w.expiry_date);
        const when = d <= 0 ? "today" : d === 1 ? "tomorrow" : `in ${d} days`;
        return `${escapeHtml(w.name)} (${num(w.quantity, unitOf(w.name))}) expires <span class="warn-word">${when}</span>`;
    });
    return say(`${parts.join("; ")}. Use these first.`, "sous warn");
}

function answerForecast(iso) {
    const top = [...state.plan].sort((a, b) => b.predicted_quantity - a.predicted_quantity);
    const list = top.map((r) => `${escapeHtml(r.name)} ${num(r.predicted_quantity, unitOf(r.name))}`).join(", ");
    const weekend = [0, 6].includes(fromISO(iso).getDay());
    return say(`Forecast for ${prettyDate(iso)}${weekend ? ", a weekend day, so expect a busier service" : ""}: ${list}.`);
}

function answerOrder(iso) {
    const toOrder = state.plan.filter((r) => r.recommended_order_qty > 0);
    if (!toOrder.length) return say(`You're fully stocked for ${prettyDate(iso)}. No order needed.`);
    const list = toOrder.map((r) => `${num(r.recommended_order_qty, unitOf(r.name))} of ${escapeHtml(r.name)}`).join(" and ");
    return say(`For ${prettyDate(iso)}, I recommend ordering ${list}.`, "sous warn");
}

function answerStock() {
    const list = state.inventory.map((i) => `${escapeHtml(i.name)} ${num(i.quantity, i.unit)}`).join(", ");
    return say(`On hand right now: ${list}.`);
}

// Turn words like "saturday", "tomorrow" or "2026-12-05" into a date.
function parseDay(text) {
    const iso = text.match(/\d{4}-\d{2}-\d{2}/);
    if (iso) return iso[0];
    if (/\btoday\b/.test(text)) return toISO(new Date());
    if (/\btomorrow\b/.test(text)) return toISO(new Date(Date.now() + DAY_MS));
    if (/\bweekend\b/.test(text)) return nextWeekday(6);
    const day = WEEKDAYS.findIndex((d) => text.includes(d) || text.includes(d.slice(0, 3) + " "));
    return day >= 0 ? nextWeekday(day) : null;
}

async function handleCommand(raw) {
    const text = raw.trim().toLowerCase();
    if (!text) return;
    say(escapeHtml(raw.trim()), "you");
    sous(true);
    try {
        const day = parseDay(text + " ");
        if (/expir|waste|spoil|use first/.test(text)) {
            await answerWaste();
        } else if (/order|buy|purchase|restock/.test(text)) {
            const iso = day || state.planDate;
            await loadPlan(iso);
            await answerOrder(iso);
            document.getElementById("order").scrollIntoView({ block: "nearest" });
        } else if (/forecast|predict|demand|need|sell/.test(text)) {
            const iso = day || state.planDate;
            await loadPlan(iso);
            await answerForecast(iso);
            document.getElementById("forecast").scrollIntoView({ block: "nearest" });
        } else if (/stock|inventory|have|on hand/.test(text)) {
            await answerStock();
        } else {
            await say("I can answer: what's expiring, forecast for a day, what to order for a day, or what's in stock. Try “order for saturday”.");
        }
    } catch (err) {
        await say("That request didn't reach the engine. Check that server.py is still running, then try again.", "sous error");
        console.error(err);
    }
    sous(false);
}

// ---------- Wire up controls ----------
$("command-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("command-input");
    handleCommand(input.value);
    input.value = "";
});

$("chips").addEventListener("click", (e) => {
    const cmd = e.target.dataset && e.target.dataset.cmd;
    if (cmd) handleCommand(cmd);
});

$("plan-date").addEventListener("change", async (e) => {
    if (!e.target.value) return;
    try { await loadPlan(e.target.value); } catch (err) { setLink(false); console.error(err); }
});

boot();
