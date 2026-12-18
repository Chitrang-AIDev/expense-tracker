import { apiFetch } from "./api.js";
import { el, formatCurrency, formatMonthLabel, getModal, setInlineError, showAlert } from "./utils.js";

const STATUS_META = {
  ok: { label: "On track", badgeClass: "bg-success-subtle text-success-emphasis", barClass: "bg-success" },
  warning: { label: "Near limit", badgeClass: "bg-warning-subtle text-warning-emphasis", barClass: "bg-warning" },
  exceeded: { label: "Exceeded", badgeClass: "bg-danger-subtle text-danger-emphasis", barClass: "bg-danger" },
};

let editingBudgetId = null;

function buildBudgetCard(item, callbacks) {
  const meta = STATUS_META[item.status] || STATUS_META.ok;
  const remainingNum = Number(item.remaining_num ?? item.remaining ?? 0);
  const remainingText =
    remainingNum >= 0
      ? `${formatCurrency(remainingNum)} remaining`
      : `${formatCurrency(Math.abs(remainingNum))} over budget`;

  const cardClasses = item.is_overall
    ? "budget-item budget-item-overall border rounded-3 p-3 bg-body-tertiary"
    : "budget-item border rounded-3 p-3 h-100 bg-white";

  const progressBar = el("div", {
    className: `progress-bar ${meta.barClass}`,
    role: "progressbar",
    style: `width: ${Math.min(100, Math.max(0, Number(item.progress_pct || 0)))}%`,
    "aria-valuenow": String(item.percent_used ?? 0),
    "aria-valuemin": "0",
    "aria-valuemax": "100",
  });

  const actions = el(
    "div",
    { className: "d-flex gap-1" },
    el(
      "button",
      {
        type: "button",
        className: "btn btn-sm btn-outline-secondary py-0 px-2",
        onClick: () => callbacks.onEdit(item),
      },
      "Edit"
    ),
    el(
      "button",
      {
        type: "button",
        className: "btn btn-sm btn-outline-danger py-0 px-2",
        onClick: () => callbacks.onDelete(item),
      },
      "Delete"
    )
  );

  const card = el(
    "div",
    { className: cardClasses },
    el(
      "div",
      { className: "d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2" },
      el(
        "div",
        { className: "d-flex align-items-center gap-2" },
        el("span", { className: "fw-semibold" }, item.category_name),
        el("span", { className: `badge rounded-pill ${meta.badgeClass}` }, meta.label)
      ),
      actions
    ),
    el(
      "div",
      { className: "d-flex justify-content-between small mb-1 tabular-nums" },
      el("span", { className: "fw-medium" }, `${formatCurrency(item.spent)} spent`),
      el("span", { className: "text-muted" }, `Limit: ${formatCurrency(item.limit)}`)
    ),
    el("div", { className: "progress mb-2", style: "height: 10px;" }, progressBar),
    el(
      "div",
      { className: "d-flex justify-content-between small" },
      el(
        "span",
        { className: remainingNum < 0 ? "text-danger fw-medium" : "text-muted" },
        remainingText
      ),
      el("span", { className: "fw-semibold tabular-nums" }, `${Number(item.percent_used).toFixed(1)}%`)
    )
  );

  return el("div", { className: item.is_overall ? "col-12" : "col-12 col-md-6" }, card);
}

export function renderBudgets(data, { onEdit, onDelete, onAdd }) {
  const list = document.getElementById("budgetList");
  const monthLabel = document.getElementById("budgetMonthLabel");
  const badges = document.getElementById("budgetSummaryBadges");
  if (!list) return;

  if (monthLabel) monthLabel.textContent = formatMonthLabel(data?.month || "");

  if (badges) {
    badges.replaceChildren();
    if ((data?.exceeded_count || 0) > 0) {
      badges.append(
        el(
          "span",
          { className: "badge rounded-pill bg-danger-subtle text-danger-emphasis" },
          `${data.exceeded_count} exceeded`
        )
      );
    }
    if ((data?.warning_count || 0) > 0) {
      badges.append(
        el(
          "span",
          { className: "badge rounded-pill bg-warning-subtle text-warning-emphasis" },
          `${data.warning_count} near limit`
        )
      );
    }
  }

  const items = Array.isArray(data?.items) ? data.items : [];
  if (items.length === 0) {
    list.replaceChildren(
      el(
        "div",
        { className: "col-12 text-center py-4 text-muted" },
        el("p", { className: "mb-2" }, "No monthly budgets set for this month yet."),
        el(
          "button",
          {
            type: "button",
            className: "btn btn-sm btn-outline-primary",
            onClick: onAdd,
          },
          "+ Set First Budget"
        )
      )
    );
    return;
  }

  list.replaceChildren(...items.map((item) => buildBudgetCard(item, { onEdit, onDelete })));
}

export function populateBudgetCategorySelect(categories, selectedVal = "") {
  const select = document.getElementById("budgetCategory");
  if (!select) return;
  const expenseCats = (categories || []).filter((c) => c.kind === "expense");
  select.replaceChildren(
    el("option", { value: "" }, "Overall Monthly Budget (All Expenses)"),
    ...expenseCats.map((c) => el("option", { value: String(c.id) }, c.name))
  );
  select.value = selectedVal === null || selectedVal === undefined ? "" : String(selectedVal);
}

export function openBudgetModal({ budget = null, month, categories }) {
  editingBudgetId = budget ? budget.id : null;
  setInlineError("budgetFormError", "");

  const title = document.getElementById("budgetModalLabel");
  const monthInput = document.getElementById("budgetMonth");
  const catSelect = document.getElementById("budgetCategory");
  const limitInput = document.getElementById("budgetLimit");
  const submitBtn = document.getElementById("budgetSubmitBtn");

  populateBudgetCategorySelect(categories, budget ? budget.category_id : "");

  if (budget) {
    title.textContent = "Edit Monthly Budget";
    submitBtn.textContent = "Save Limit";
    monthInput.value = budget.month;
    monthInput.disabled = true;
    catSelect.disabled = true;
    limitInput.value = budget.limit;
  } else {
    title.textContent = "Set Monthly Budget";
    submitBtn.textContent = "Create Budget";
    monthInput.value = month;
    monthInput.disabled = false;
    catSelect.disabled = false;
    limitInput.value = "";
  }

  getModal("budgetModal")?.show();
}

export async function handleBudgetSubmit(event, onSaved) {
  event.preventDefault();
  setInlineError("budgetFormError", "");

  const month = document.getElementById("budgetMonth").value.trim();
  const catRaw = document.getElementById("budgetCategory").value;
  const limit = document.getElementById("budgetLimit").value.trim();

  if (!limit || Number(limit) <= 0) {
    setInlineError("budgetFormError", "Please enter a valid positive budget limit.");
    return;
  }

  const submitBtn = document.getElementById("budgetSubmitBtn");
  submitBtn.disabled = true;

  try {
    if (editingBudgetId) {
      await apiFetch(`/api/budgets/${editingBudgetId}`, {
        method: "PUT",
        body: { limit },
      });
      showAlert("Budget limit updated.", "success");
    } else {
      await apiFetch("/api/budgets", {
        method: "POST",
        body: {
          month,
          category_id: catRaw ? Number(catRaw) : null,
          limit,
        },
      });
      showAlert("Budget created.", "success");
    }
    getModal("budgetModal")?.hide();
    await onSaved(month);
  } catch (err) {
    setInlineError("budgetFormError", err.message);
  } finally {
    submitBtn.disabled = false;
  }
}

export async function deleteBudget(budget, onDeleted) {
  const ok = window.confirm(`Delete budget for "${budget.category_name}" (${budget.month})?`);
  if (!ok) return;
  try {
    await apiFetch(`/api/budgets/${budget.id}`, { method: "DELETE" });
    showAlert("Budget deleted.", "success");
    await onDeleted();
  } catch (err) {
    showAlert(err.message, "danger");
  }
}
