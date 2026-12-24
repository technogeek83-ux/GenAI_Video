import { isActive } from "./state.js";
import { options } from "./board.js";

const $ = (selector, root = document) => root.querySelector(selector);

const NS = "http://www.w3.org/2000/svg";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  for (const kid of kids.flat()) if (kid != null) node.append(kid.nodeType ? kid : document.createTextNode(kid));
  return node;
}

function icon(name) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (method !== "GET") options.headers["X-Studio"] = "1";
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Can't reach the studio. Is its window still open?");
  }
  let data = null;
  try { data = await response.json(); } catch { /* no body */ }
  if (!response.ok) {
    const error = new Error((data && data.error) || `Request failed (${response.status})`);
    error.stale = !!(data && data.stale);
    throw error;
  }
  return data;
}

const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode */ } },
};

function timeAgo(seconds) {
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - seconds);
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return `${Math.floor(diff / 86400)} d ago`;
}

const fmtSize = (bytes) => (bytes > 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

const fmtClock = (seconds) => `${Math.floor(seconds / 60)}m${String(seconds % 60).padStart(2, "0")}s`;

const fmtRuntime = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// A running job's clock is counted here, every second, from the time the server says it started.

const sinceText = (started) => ` · ${fmtClock(Math.max(0, Math.floor(Date.now() / 1000) - started))}`;

function setWithClock(node, text, job) {
  node.textContent = text.replace(/ \(\d+m\d\ds\)$/, "");  // older servers put a clock in the text
  if (job.started && isActive(job)) node.append(el("span", { "data-since": String(job.started) }, sinceText(job.started)));
}
setInterval(() => {
  for (const node of document.querySelectorAll("[data-since]")) node.textContent = sinceText(Number(node.dataset.since));
}, 1000);

const newId = (prefix) => prefix + Math.random().toString(36).slice(2, 8).padEnd(3, "0");

const media = (path) => "/media/" + path.split("/").map(encodeURIComponent).join("/");

function toast(message, kind = "info", link) {
  const box = $("#toasts");
  const node = el("div", { class: "toast" + (kind === "error" ? " error" : "") }, el("span", {}, message));
  if (link) node.append(el("a", { href: link.href, download: true, style: null }, " ", link.label));
  const close = el("button", { "aria-label": "Dismiss" }, "×");
  close.addEventListener("click", () => node.remove());
  node.append(close);
  box.append(node);
  setTimeout(() => node.remove(), kind === "error" ? 12000 : 6000);
}

function confirmDialog({ title, body, ok = "OK", danger = false }) {
  const dialog = $("#confirmDialog");
  $("#confirmTitle").textContent = title;
  $("#confirmBody").textContent = body;
  const button = $("#confirmOk");
  button.textContent = ok;
  button.classList.toggle("danger-text", danger);
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
    dialog.showModal();
  });
}

// Make a text box as tall as its text (up to a limit), so nothing is hidden behind a scrollbar.

function growToFit(box) {
  if (!box.offsetParent) return; // not visible yet; measured on the next update
  box.style.setProperty("height", "auto");
  box.style.setProperty("height", Math.min(box.scrollHeight + 2, 260) + "px");
}

// Set a field from the project unless the user is typing in it.

function fill(input, value) {
  if (document.activeElement !== input && input.value !== value) input.value = value;
}

export { $, NS, sleep, el, icon, api, store, timeAgo, fmtSize, fmtClock, fmtRuntime, plural, sinceText, setWithClock, newId, media, toast, confirmDialog, growToFit, fill };
