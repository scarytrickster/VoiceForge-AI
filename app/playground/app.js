import { readEvents } from "./stream.js";

const $ = id => document.getElementById(id);
const api = "/api/v1";
const storageKey = "voiceforge.playground";
let agents = [];
let agent = null;
let conversations = [];
let current = null;
let busy = false;
let loaded = false;
let controller = null;
let editing = false;
let reservationsAllowed = false;
let reservations = [];

// A small waveform, drawn locally so the playground makes no third-party requests.
for (let i = 0; i < 26; i++) {
  const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
  const y = 2 + i * 4;
  line.setAttribute("d", `M0 55 C80 55 76 ${y} 128 55 S190 ${160 - 2*y} 230 55 S300 ${y} 380 55`);
  $("art").append(line);
}

function remember() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({
      agent: agent?.id, conversation: current?.id, streaming: $("stream").checked,
    }));
  } catch {
    // Storage can be disabled. The saved history is still available via the API.
  }
}

function notice(message = "", error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}

async function request(path, { method = "GET", data, signal, stream = false } = {}) {
  const response = await fetch(api + path, {
    method, signal, cache: "no-store",
    headers: {
      Accept: stream ? "text/event-stream" : "application/json",
      ...(data && { "Content-Type": "application/json" }),
    },
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const message = Array.isArray(detail) ? detail.map(item => item.msg).join(". ") : detail;
    const error = new Error(message || `Request failed (HTTP ${response.status}).`);
    error.status = response.status;
    throw error;
  }
  if (!stream) return response.json();
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw new Error("Expected a streamed reply.");
  }
  return response.body;
}

// Existing list APIs use arrays and offset pagination with a maximum page size of 100.
async function allPages(path, filters = {}) {
  const rows = [];
  while (true) {
    const query = new URLSearchParams({ ...filters, limit: 100, offset: rows.length });
    const page = await request(path + "?" + query);
    rows.push(...page);
    if (page.length < 100) return rows;
  }
}

function syncControls() {
  const writable = loaded && agent?.is_active && current?.status === "open";
  $("agents").disabled = busy || !agent;
  $("editAgent").disabled = busy || !agent;
  $("newChat").disabled = busy || !agent?.is_active;
  for (const id of ["add", "stream", "reload", "action", "cancel", "save"]) $(id).disabled = busy;
  for (const button of $("conversations").children) button.disabled = busy;
  $("input").disabled = busy || !writable;
  $("send").disabled = busy || !writable || !$("input").value.trim();
  $("stop").hidden = !controller;
  $("send").hidden = Boolean(controller);
  $("input").placeholder = !loaded ? "Loading…" : !current ? "Start a conversation to send a message"
    : !agent.is_active ? "This agent is inactive" : !writable ? "This conversation is closed" : "Type a message…";
  $("newChat").title = agent && !agent.is_active ? "Activate this agent to start a conversation" : "";
  const canReserve = !busy && reservationsAllowed && current?.status === "open" && agent?.is_active;
  for (const id of ["partySize", "reservationDate", "reservationTime", "checkAvailability", "prepareReservation"]) {
    $(id).disabled = !canReserve;
  }
  for (const button of $("reservationList").querySelectorAll("button")) button.disabled = busy;
}

const restaurantZone = "Asia/Kolkata";
const restaurantHours = [[11, 20], null, [12, 21], [12, 21], [12, 21], [12, 22], [11, 22]];

function restaurantToday() {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: restaurantZone, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date()).map(part => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

function updateReservationTimes() {
  const day = $("reservationDate").value;
  const previous = $("reservationTime").value;
  const select = $("reservationTime");
  select.replaceChildren();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  const hours = restaurantHours[weekday];
  if (!hours) {
    select.add(new Option("Closed on Mondays", ""));
    return;
  }
  for (let minutes = hours[0] * 60; minutes + 90 <= hours[1] * 60; minutes += 90) {
    const time = `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
    const option = new Option(time, time);
    option.disabled = Date.parse(`${day}T${time}:00+05:30`) <= Date.now();
    select.add(option);
  }
  if (Array.from(select.options).some(option => option.value === previous && !option.disabled)) {
    select.value = previous;
  } else {
    select.value = Array.from(select.options).find(option => !option.disabled)?.value || "";
  }
}

function slotPayload() {
  const partySize = Number($("partySize").value);
  const day = $("reservationDate").value;
  const time = $("reservationTime").value;
  if (!Number.isInteger(partySize) || partySize < 1 || partySize > 8) {
    throw new Error("Party size must be a whole number from 1 to 8.");
  }
  if (!day || day < restaurantToday() || !time) {
    throw new Error("Choose a future open slot in Asia/Kolkata.");
  }
  const startsAt = `${day}T${time}:00+05:30`;
  if (Date.parse(startsAt) <= Date.now()) throw new Error("Choose a future reservation time.");
  return { party_size: partySize, starts_at: startsAt };
}

function reservationMessage(error) {
  if (error.status === 409 && /available|taken|conflict/i.test(error.message)) {
    return "No suitable table is available for this slot. Choose another time or party size.";
  }
  if (error.status === 409 && /different party/i.test(error.message)) {
    return "This conversation already has a reservation for that time with a different party size.";
  }
  return error.message;
}

function reservationNotice(message = "", error = false) {
  $("reservationNotice").textContent = message;
  $("reservationNotice").classList.toggle("error", error);
}

function renderReservations() {
  const list = $("reservationList");
  list.replaceChildren();
  if (!reservations.length) {
    const empty = document.createElement("p");
    empty.textContent = "No reservations for this conversation yet.";
    list.append(empty);
  }
  for (const row of reservations) {
    const card = document.createElement("div");
    card.className = "reservation-card";
    const badge = document.createElement("span");
    badge.className = `reservation-status ${row.status}`;
    badge.textContent = row.status;
    const details = document.createElement("span");
    details.textContent = `${new Intl.DateTimeFormat("en-IN", {
      timeZone: restaurantZone, dateStyle: "medium", timeStyle: "short",
    }).format(new Date(row.starts_at))} · ${row.party_size} ${row.party_size === 1 ? "guest" : "guests"}`;
    card.append(badge, details);
    if (row.status === "pending") {
      const confirm = document.createElement("button");
      confirm.textContent = "Confirm booking";
      confirm.onclick = () => changeReservation(row.id, "confirm");
      card.append(confirm);
    }
    if (row.status !== "cancelled") {
      const cancel = document.createElement("button");
      cancel.textContent = "Cancel reservation";
      cancel.onclick = () => changeReservation(row.id, "cancel");
      card.append(cancel);
    }
    list.append(card);
  }
  syncControls();
}

async function loadReservations() {
  reservations = [];
  reservationsAllowed = false;
  renderReservations();
  if (!current) return;
  const path = `/conversations/${current.id}/reservations`;
  try {
    reservations = await allPages(path);
    reservationsAllowed = true;
    renderReservations();
    reservationNotice(current.status === "closed" ? "This conversation is closed. Existing reservations can still be reviewed." : "");
  } catch (error) {
    reservationNotice(error.status === 404
      ? "Reservations are available only for the configured TableTalk agent."
      : `Could not load reservations: ${error.message}`, true);
  }
}

async function changeReservation(id, action) {
  await run(`${action === "confirm" ? "Confirming" : "Cancelling"} reservation…`, async () => {
    try {
      const path = `/conversations/${current.id}/reservations/${id}`;
      await request(`${path}/${action}`, { method: "POST", data: { confirm: true } });
      await request(path);
      await loadReservations();
      reservationNotice(action === "confirm" ? "Reservation confirmed." : "Reservation cancelled.");
    } catch (error) {
      await loadReservations();
      reservationNotice(reservationMessage(error), true);
    }
  });
}

$("reservationDate").onchange = updateReservationTimes;
$("checkAvailability").onclick = () => run("Checking availability…", async () => {
  try {
    const result = await request(`/conversations/${current.id}/reservations/availability`, {
      method: "POST", data: slotPayload(),
    });
    reservationNotice(result.available ? "A suitable table is available. Prepare a reservation to continue."
      : "No suitable table is available for this slot. Choose another time or party size.", !result.available);
    await loadReservations();
    // Keep the result visible after refreshing reservation history.
    reservationNotice(result.available ? "A suitable table is available. Prepare a reservation to continue."
      : "No suitable table is available for this slot. Choose another time or party size.", !result.available);
  } catch (error) {
    reservationNotice(reservationMessage(error), true);
  }
});
$("reservationForm").onsubmit = event => {
  event.preventDefault();
  run("Preparing reservation…", async () => {
    try {
      const row = await request(`/conversations/${current.id}/reservations`, {
        method: "POST", data: slotPayload(),
      });
      await request(`/conversations/${current.id}/reservations/${row.id}`);
      await loadReservations();
      reservationNotice(row.status === "confirmed" ? "This reservation is already confirmed."
        : "Reservation prepared. Select Confirm booking to finalize it.");
    } catch (error) {
      await loadReservations();
      reservationNotice(reservationMessage(error), true);
    }
  });
};

// Serialize UI actions so a late network response cannot replace another conversation.
async function run(label, work) {
  if (busy) return;
  busy = true;
  notice(label);
  syncControls();
  try {
    await work();
    notice();
  } catch (error) {
    if ($("editor").open) {
      $("formError").textContent = error.message;
      notice();
    } else {
      notice(error.message, true);
    }
  } finally {
    busy = false;
    syncControls();
  }
}

function metrics(ttft, latency, usage) {
  const ms = value => value == null ? "—" : Math.round(value) + " ms";
  $("ttft").textContent = ms(ttft);
  $("latency").textContent = ms(latency);
  $("tokensUsed").textContent = usage?.total_tokens ?? "—";
  $("tokensUsed").title = usage ? `${usage.prompt_tokens} prompt · ${usage.completion_tokens} completion` : "";
}

function welcome(title, hint, action) {
  $("welcome").hidden = false;
  $("title").textContent = title;
  $("hint").textContent = hint;
  $("action").hidden = !action;
  $("action").textContent = action ? $(action).textContent || $(action).title : "";
  $("action").onclick = () => $(action).click();
}

function renderList() {
  $("count").textContent = conversations.length;
  const list = $("conversations");
  list.replaceChildren();
  if (!conversations.length) {
    const empty = document.createElement("p");
    empty.textContent = "No conversations yet";
    list.append(empty);
  }
  for (const item of conversations) {
    const button = document.createElement("button");
    button.setAttribute("aria-current", String(item.id === current?.id));
    button.title = item.id;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(svg.namespaceURI, "use");
    use.setAttribute("href", "#bubble");
    svg.append(use);
    const label = document.createElement("span");
    const channel = { chat: "Chat", web_voice: "Web voice", phone_call: "Phone call" }[item.channel];
    label.textContent = `${channel} · ${item.id.slice(0, 8)}`;
    const date = document.createElement("small");
    date.textContent = new Date(item.created_at).toLocaleString(undefined, {
      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    }) + (item.status === "closed" ? " · Closed" : "");
    label.append(date);
    button.append(svg, label);
    button.onclick = () => run("Loading history…", () => openConversation(item));
    list.append(button);
  }
}

function message(role, content) {
  $("welcome").hidden = true;
  const article = document.createElement("article");
  article.className = role;
  const label = document.createElement("strong");
  label.textContent = role === "assistant" ? agent.name : role === "user" ? "You" : "System";
  const text = document.createElement("p");
  text.textContent = content;
  article.append(label, text);
  $("messages").append(article);
  return text;
}

function bottom() {
  $("thread").scrollTop = $("thread").scrollHeight;
}

async function openConversation(item) {
  menu(false);
  loaded = false;
  current = item;
  $("reservationPanel").hidden = !current;
  $("reservationDate").min = restaurantToday();
  if (!$("reservationDate").value || $("reservationDate").value < restaurantToday()) {
    $("reservationDate").value = restaurantToday();
  }
  updateReservationTimes();
  reservationNotice();
  $("input").value = "";
  renderList();
  metrics();
  $("messages").replaceChildren();
  $("welcome").hidden = true;
  if (current) {
    const rows = await allPages(`/conversations/${current.id}/messages`);
    for (const row of rows) message(row.role, row.content);
    bottom();
  }
  await loadReservations();
  if (!$("messages").childElementCount) {
    if (!agent) welcome("Create your first agent", "Give your agent a name and a system prompt to begin.", "add");
    else if (!agent.is_active) welcome("Agent inactive", "Activate this agent to send messages.", "editAgent");
    else if (!current) welcome("Start a conversation", `Create a new chat with ${agent.name}.`, "newChat");
    else if (current.status === "closed") welcome("Conversation closed", "This chat has no messages.", "newChat");
    else welcome(`Chat with ${agent.name}`, "Send a message below to test your agent.");
  }
  loaded = true;
  remember();
}

async function selectAgent(id, conversationId) {
  loaded = false;
  agent = agents.find(item => item.id === id) || agents.find(item => item.is_active) || agents[0];
  $("agents").replaceChildren(...agents.map(item =>
    new Option(item.name + (item.is_active ? "" : " (inactive)"), item.id)));
  if (!agent) $("agents").add(new Option("No agents", ""));
  $("agents").value = agent?.id || "";
  current = null;
  conversations = [];
  renderList();
  $("welcome").hidden = true;
  $("messages").replaceChildren();
  if (agent) conversations = await allPages("/conversations", { agent_id: agent.id });
  await openConversation(conversations.find(item => item.id === conversationId) || conversations[0]);
}

async function refresh(agentId, conversationId) {
  agents = await allPages("/agents");
  await selectAgent(agentId, conversationId);
}

function menu(open) {
  $("sidebar").classList.toggle("open", open);
  $("shade").hidden = !open;
}
$("menu").onclick = () => menu(true);
$("hideMenu").onclick = $("shade").onclick = () => menu(false);
$("agents").onchange = () => run("Loading conversations…", () => selectAgent($("agents").value));
$("reload").onclick = () => run("Refreshing…", () => refresh(agent?.id, current?.id));
$("newChat").onclick = () => run("Creating conversation…", async () => {
  const item = await request("/conversations", {
    method: "POST", data: { agent_id: agent.id, channel: "chat" },
  });
  conversations.unshift(item);
  $("input").value = "";
  await openConversation(item);
  $("conversations").scrollTop = 0;
});

function edit(existing) {
  menu(false);
  editing = existing;
  $("editorTitle").textContent = existing ? "Edit agent" : "Create agent";
  $("name").value = existing ? agent.name : "";
  $("prompt").value = existing ? agent.system_prompt : "";
  $("active").checked = existing ? agent.is_active : true;
  $("formError").textContent = "";
  $("editor").showModal();
}
$("add").onclick = () => edit(false);
$("editAgent").onclick = () => edit(true);
$("cancel").onclick = () => $("editor").close();
$("editor").oncancel = e => { if (busy) e.preventDefault(); };
$("agentForm").onsubmit = e => {
  e.preventDefault();
  run("Saving agent…", async () => {
    const data = { name: $("name").value.trim(), system_prompt: $("prompt").value.trim(), is_active: $("active").checked };
    if (!data.name || !data.system_prompt) throw new Error("Enter a name and a system prompt.");
    const saved = await request(editing ? "/agents/" + agent.id : "/agents", {
      method: editing ? "PATCH" : "POST", data,
    });
    $("editor").close();
    if (editing) agents = agents.map(item => item.id === saved.id ? saved : item);
    else agents.unshift(saved);
    await selectAgent(saved.id, editing ? current?.id : null);
  });
};

const failures = {
  timeout: "Generation timed out.",
  rate_limited: "Rate limit reached. Try again later.",
  generation_failed: "The provider could not finish this reply.",
  conversation_closed: "The conversation closed during generation.",
  save_failed: "The reply could not be saved.",
};

async function streamReply(body, reply) {
  for await (const { name, data } of readEvents(body)) {
    if (name === "start") notice("Generating…");
    if (name === "delta") {
      const thread = $("thread");
      const follow = thread.scrollHeight - thread.clientHeight - thread.scrollTop < 80;
      reply.append(data.text);
      if (follow) bottom();
    }
    if (name === "error") throw new Error(failures[data.code] || "Streaming failed.");
    if (name === "done") return data;
  }
  throw new Error("The stream ended before completion.");
}

async function sendMessage(content) {
  const streaming = $("stream").checked;
  controller = streaming ? new AbortController() : null;
  syncControls();
  metrics();
  $("input").value = "";
  message("user", content);
  const reply = message("assistant", "");
  bottom();
  const started = performance.now();
  try {
    const result = await request(`/conversations/${current.id}/chat${streaming ? "/stream" : ""}`, {
      method: "POST", data: { content }, stream: streaming, signal: controller?.signal,
    });
    const stats = streaming ? await streamReply(result, reply) : result;
    if (!streaming) {
      reply.textContent = result.message.content;
      bottom();
    }
    metrics(stats.ttft_ms, performance.now() - started, stats.usage);
  } catch (error) {
    const reason = controller?.signal.aborted ? "Generation stopped." : error.message;
    controller = null;
    syncControls();
    notice("Checking saved history…");
    // A failed or cancelled POST may already have committed the user message.
    try {
      await refresh(agent.id, current.id);
    } catch {
      reply.parentElement.remove();
      loaded = false;
      throw new Error(reason + " Refresh to check saved history.");
    }
    throw new Error(reason + " Showing saved history.");
  } finally {
    controller = null;
  }
}

$("stream").onchange = remember;
$("stop").onclick = () => controller?.abort();
$("input").oninput = syncControls;
$("input").onkeydown = e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
};
$("composer").onsubmit = async e => {
  e.preventDefault();
  const content = $("input").value.trim();
  if (!content || $("send").disabled) return;
  await run("Waiting for reply…", () => sendMessage(content));
  $("input").focus();
};

let saved = {};
try { saved = JSON.parse(localStorage.getItem(storageKey)) || {}; } catch { /* Use defaults. */ }
$("stream").checked = saved.streaming !== false;
run("Loading agents…", async () => {
  try {
    await refresh(saved.agent, saved.conversation);
  } catch (error) {
    welcome("Could not load the playground", "Check the database connection and try again.", "reload");
    throw error;
  }
});
