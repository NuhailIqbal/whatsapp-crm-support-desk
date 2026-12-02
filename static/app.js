"use strict";

const labels = { synced: "Synced", needs_review: "Needs review", retry: "Retry required" };
const queueLabels = { sales: "Sales", support: "Support", billing: "Billing" };
const byId = (id) => document.getElementById(id);
const formatTime = new Intl.DateTimeFormat(undefined, { dateStyle: "short", timeStyle: "short" });
let selected = null;
let busy = false;

const escape = (value) => String(value).replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);

async function request(path, method = "GET", data) {
  const options = { method };
  if (data) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "The request failed.");
  return payload;
}

function status(message) {
  return `<span class="status ${escape(message.status)}">${escape(labels[message.status])}</span>`;
}

function notify(text, error = false) {
  byId("notice").textContent = text;
  byId("notice").classList.toggle("error", error);
}

function renderList(messages) {
  byId("messages").replaceChildren();
  for (const message of messages) {
    const button = document.createElement("button");
    button.className = "message-button";
    button.type = "button";
    button.dataset.id = message.id;
    button.setAttribute("aria-pressed", String(message.id === selected));
    const initials = message.name.split(" ").map((part) => part[0] || "").slice(0, 2).join("");
    button.innerHTML = `
      <span class="avatar" aria-hidden="true">${escape(initials)}</span>
      <span class="message-copy"><strong>${escape(message.name)}</strong>
      <span class="preview">${escape(message.body)}</span></span>${status(message)}`;
    byId("messages").append(button);
  }
  if (!messages.length) byId("messages").innerHTML = '<p class="empty">No messages match this status.</p>';
}

function renderDetail({ message, activity, contact }) {
  let workflow = "";
  if (message.status === "retry") {
    workflow = '<button class="primary" data-action="retry">Retry CRM sync</button>';
  } else if (message.status === "needs_review") {
    workflow = `<label class="sr-only" for="review-queue">Assign queue</label>
      <select id="review-queue"><option value="billing">Billing</option>
      <option value="support">Support</option><option value="sales">Sales</option></select>
      <button class="primary" data-action="review">Approve routing</button>`;
  }

  const history = activity.map(({ action, detail, created_at }) => `<li>
    <strong>${escape(action)}</strong>
    <time datetime="${escape(created_at)}">${escape(formatTime.format(new Date(created_at)))}</time>
    <p>${escape(detail)}</p></li>`).join("");

  byId("detail").innerHTML = `
    <div class="detail-header"><div><h2>${escape(message.name)}</h2>
      <p>${escape(message.phone)} · WhatsApp</p></div>${status(message)}</div>
    <div class="detail-content">
      <blockquote class="quote">${escape(message.body)}</blockquote>
      <dl class="details-grid">
        <div><dt>Queue</dt><dd>${escape(queueLabels[message.queue] || "Unassigned")}</dd></div>
        <div><dt>Sync attempts</dt><dd>${escape(message.attempts)}</dd></div>
        <div><dt>CRM contact</dt><dd>${contact ? "On file" : "Pending"}</dd></div>
      </dl>
      <div class="actions">${workflow}<button data-action="replay">Replay delivery</button></div>
      <section class="timeline"><h3>Activity</h3><ol>${history}</ol></section>
    </div>`;
}

async function refresh(preferred = selected) {
  const { stats, messages } = await request("/api/inbox");
  Object.entries(stats).forEach(([key, value]) => { byId(key).textContent = value; });
  const filter = byId("filter").value;
  const filtered = filter ? messages.filter((message) => message.status === filter) : messages;
  selected = filtered.some((message) => message.id === preferred) ? preferred : filtered[0]?.id;
  renderList(filtered);
  if (selected) {
    renderDetail(await request("/api/messages/" + encodeURIComponent(selected)));
  } else {
    byId("detail").innerHTML = '<p class="empty">Select a message or send a sample event.</p>';
  }
}

async function run(task) {
  if (busy) return;
  busy = true;
  byId("send").disabled = true;
  byId("filter").disabled = true;
  byId("detail").querySelectorAll("button, select").forEach((el) => { el.disabled = true; });
  try {
    await task();
  } catch (error) {
    notify(error.message, true);
  } finally {
    busy = false;
    byId("send").disabled = false;
    byId("filter").disabled = false;
    byId("detail").querySelectorAll("button, select").forEach((el) => { el.disabled = false; });
  }
}

byId("send").addEventListener("click", () => run(async () => {
  const result = await request("/api/demo/" + byId("scenario").value, "POST");
  byId("filter").value = "";
  await refresh(result.message.id);
  notify("Sample message received.");
}));

byId("filter").addEventListener("change", () => run(() => refresh()));
byId("messages").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-id]");
  if (button) run(() => refresh(button.dataset.id));
});

byId("detail").addEventListener("click", (event) => {
  const action = event.target.closest("button[data-action]")?.dataset.action;
  if (!action || !selected) return;
  run(async () => {
    const data = action === "review" ? { queue: byId("review-queue").value } : undefined;
    await request("/api/messages/" + encodeURIComponent(selected) + "/" + action, "POST", data);
    if (action !== "replay") byId("filter").value = "";
    await refresh();
    notify({
      replay: "Duplicate ignored. The message and CRM record stayed the same.",
      retry: "Retry succeeded. The CRM contact is on file.",
      review: "Routing approved and the CRM contact synced.",
    }[action]);
  });
});

run(() => refresh());
