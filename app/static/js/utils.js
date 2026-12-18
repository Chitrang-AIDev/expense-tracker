const inrFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatCurrency(value) {
  const num = Number(value ?? 0);
  if (!Number.isFinite(num)) return inrFormatter.format(0);
  return inrFormatter.format(num);
}

export function todayIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function formatMonthLabel(ym) {
  if (!ym || !/^\d{4}-\d{2}$/.test(ym)) return ym || "";
  const [y, m] = ym.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-IN", {
    month: "long",
    year: "numeric",
  });
}

export function debounce(fn, delayMs = 280) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => fn(...args), delayMs);
  };
}

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs || {})) {
    if (val === null || val === undefined || val === false) continue;
    if (key === "className") {
      node.className = val;
    } else if (key === "dataset") {
      Object.assign(node.dataset, val);
    } else if (key.startsWith("on") && typeof val === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), val);
    } else if (val === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(val));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function showAlert(message, type = "danger", autoHideMs = 4500) {
  const container = document.getElementById("alertContainer");
  if (!container) return;

  const wrapper = el(
    "div",
    {
      className: `alert alert-${type} alert-dismissible fade show shadow-sm py-2 px-3 mb-2`,
      role: "alert",
    },
    message,
    el("button", {
      type: "button",
      className: "btn-close py-2",
      "data-bs-dismiss": "alert",
      "aria-label": "Close",
    })
  );

  container.replaceChildren(wrapper);
  if (autoHideMs > 0) {
    window.setTimeout(() => {
      if (wrapper.parentNode === container) wrapper.remove();
    }, autoHideMs);
  }
}

export function clearAlert() {
  const container = document.getElementById("alertContainer");
  if (container) container.replaceChildren();
}

export function setInlineError(elementId, message) {
  const node = document.getElementById(elementId);
  if (!node) return;
  if (message) {
    node.textContent = message;
    node.classList.remove("d-none");
  } else {
    node.textContent = "";
    node.classList.add("d-none");
  }
}

export function getModal(elementId) {
  const node = document.getElementById(elementId);
  if (!node || !window.bootstrap?.Modal) return null;
  return window.bootstrap.Modal.getOrCreateInstance(node);
}
