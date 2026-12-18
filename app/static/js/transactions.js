import { apiFetch, downloadCsv } from "./api.js";
import { el, formatCurrency, getModal, setInlineError, showAlert, todayIso } from "./utils.js";

let editingTxId = null;

export function getFilterParams(state, includePagination = true) {
  const params = new URLSearchParams();
  const hasCustomDates = Boolean(state.startDate || state.endDate);

  if (hasCustomDates) {
    if (state.startDate) params.set("start_date", state.startDate);
    if (state.endDate) params.set("end_date", state.endDate);
  } else if (state.month) {
    params.set("month", state.month);
  }

  if (state.txType) params.set("tx_type", state.txType);
  if (state.categoryId) params.set("category_id", state.categoryId);
  if (state.search) params.set("search", state.search);

  if (includePagination) {
    params.set("limit", String(state.limit));
    params.set("offset", String(state.offset));
  }
  return params;
}

export function updateDateRangeHint(state) {
  const hint = document.getElementById("dateRangeHint");
  if (!hint) return;
  const active = Boolean(state.startDate || state.endDate);
  hint.classList.toggle("d-none", !active);
}

export function populateFilterCategories(categories, currentValue = "") {
  const select = document.getElementById("filterCategory");
  if (!select) return;
  select.replaceChildren(
    el("option", { value: "" }, "All Categories"),
    ...(categories || []).map((c) => el("option", { value: String(c.id) }, `${c.name} (${c.kind})`))
  );
  select.value = currentValue || "";
}

export function populateTxModalCategories(categories, txType, selectedId = "") {
  const select = document.getElementById("txCategory");
  if (!select) return;
  const matching = (categories || []).filter((c) => c.kind === txType);
  select.replaceChildren(
    el("option", { value: "" }, "Uncategorized"),
    ...matching.map((c) => el("option", { value: String(c.id) }, c.name))
  );
  const exists = matching.some((c) => String(c.id) === String(selectedId));
  select.value = exists ? String(selectedId) : "";
}

export function renderTransactions(data, state, { onEdit, onDelete, onPageChange }) {
  const tbody = document.getElementById("txTableBody");
  const info = document.getElementById("txCountInfo");
  const indicator = document.getElementById("pageIndicator");
  const prevBtn = document.getElementById("btnPrevPage");
  const nextBtn = document.getElementById("btnNextPage");
  if (!tbody) return;

  const items = Array.isArray(data?.items) ? data.items : [];
  const total = Number(data?.total ?? 0);
  const limit = Number(data?.limit ?? state.limit);
  const offset = Number(data?.offset ?? state.offset);

  if (items.length === 0) {
    tbody.replaceChildren(
      el(
        "tr",
        {},
        el(
          "td",
          { colspan: "6", className: "text-center text-muted py-4" },
          "No transactions match the current filters."
        )
      )
    );
  } else {
    tbody.replaceChildren(
      ...items.map((tx) => {
        const isIncome = tx.tx_type === "income";
        const typeBadge = el(
          "span",
          {
            className: `badge rounded-pill ${
              isIncome
                ? "bg-success-subtle text-success-emphasis"
                : "bg-danger-subtle text-danger-emphasis"
            }`,
          },
          isIncome ? "Income" : "Expense"
        );
        const amountCell = el(
          "td",
          {
            className: `text-end fw-semibold tabular-nums text-nowrap ${
              isIncome ? "text-success" : "text-danger"
            }`,
          },
          `${isIncome ? "+" : "-"}${formatCurrency(tx.amount)}`
        );
        const actionCell = el(
          "td",
          { className: "text-end text-nowrap" },
          el(
            "button",
            {
              type: "button",
              className: "btn btn-sm btn-outline-secondary py-0 px-2 me-1",
              onClick: () => onEdit(tx),
            },
            "Edit"
          ),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-sm btn-outline-danger py-0 px-2",
              onClick: () => onDelete(tx),
            },
            "Delete"
          )
        );

        return el(
          "tr",
          {},
          el("td", { className: "text-nowrap tabular-nums" }, tx.tx_date),
          el(
            "td",
            {},
            el("span", { className: "badge bg-light text-dark border" }, tx.category_name || "Uncategorized")
          ),
          el("td", { className: "tx-note-cell text-muted" }, tx.note || "—"),
          el("td", {}, typeBadge),
          amountCell,
          actionCell
        );
      })
    );
  }

  // Pagination summary & controls
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(total, offset + items.length);
  const currentPage = total === 0 ? 1 : Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  if (info) info.textContent = `Showing ${start}–${end} of ${total}`;
  if (indicator) indicator.textContent = `Page ${currentPage} of ${totalPages}`;
  if (prevBtn) {
    prevBtn.disabled = offset <= 0;
    prevBtn.onclick = () => onPageChange(Math.max(0, offset - limit));
  }
  if (nextBtn) {
    nextBtn.disabled = offset + limit >= total;
    nextBtn.onclick = () => onPageChange(offset + limit);
  }
}

export function openTransactionModal({ tx = null, categories }) {
  editingTxId = tx ? tx.id : null;
  setInlineError("txFormError", "");

  const title = document.getElementById("txModalLabel");
  const typeSelect = document.getElementById("txType");
  const amountInput = document.getElementById("txAmount");
  const dateInput = document.getElementById("txDate");
  const noteInput = document.getElementById("txNote");
  const submitBtn = document.getElementById("txSubmitBtn");

  if (tx) {
    title.textContent = "Edit Transaction";
    submitBtn.textContent = "Save Changes";
    typeSelect.value = tx.tx_type;
    amountInput.value = tx.amount;
    dateInput.value = tx.tx_date;
    noteInput.value = tx.note || "";
    populateTxModalCategories(categories, tx.tx_type, tx.category_id ?? "");
  } else {
    title.textContent = "Add Transaction";
    submitBtn.textContent = "Add Transaction";
    typeSelect.value = "expense";
    amountInput.value = "";
    dateInput.value = todayIso();
    noteInput.value = "";
    populateTxModalCategories(categories, "expense", "");
  }

  getModal("txModal")?.show();
}

export async function handleTransactionSubmit(event, onSaved) {
  event.preventDefault();
  setInlineError("txFormError", "");

  const txType = document.getElementById("txType").value;
  const amount = document.getElementById("txAmount").value.trim();
  const txDate = document.getElementById("txDate").value.trim();
  const catRaw = document.getElementById("txCategory").value;
  const note = document.getElementById("txNote").value.trim();

  if (!amount || Number(amount) <= 0) {
    setInlineError("txFormError", "Please enter a positive amount.");
    return;
  }

  const payload = {
    tx_type: txType,
    amount,
    tx_date: txDate || todayIso(),
    category_id: catRaw ? Number(catRaw) : null,
    note,
  };

  const submitBtn = document.getElementById("txSubmitBtn");
  submitBtn.disabled = true;

  try {
    if (editingTxId) {
      await apiFetch(`/api/transactions/${editingTxId}`, { method: "PUT", body: payload });
      showAlert("Transaction updated.", "success");
    } else {
      await apiFetch("/api/transactions", { method: "POST", body: payload });
      showAlert("Transaction added.", "success");
    }
    getModal("txModal")?.hide();
    await onSaved();
  } catch (err) {
    setInlineError("txFormError", err.message);
  } finally {
    submitBtn.disabled = false;
  }
}

export async function deleteTransaction(tx, onDeleted) {
  const ok = window.confirm(`Delete this ${tx.tx_type} of ${formatCurrency(tx.amount)}?`);
  if (!ok) return;
  try {
    await apiFetch(`/api/transactions/${tx.id}`, { method: "DELETE" });
    showAlert("Transaction deleted.", "success");
    await onDeleted();
  } catch (err) {
    showAlert(err.message, "danger");
  }
}

export async function exportFilteredCsv(state) {
  const params = getFilterParams(state, false);
  const query = params.toString();
  const url = query ? `/api/transactions/export?${query}` : "/api/transactions/export";
  try {
    await downloadCsv(url);
    showAlert("CSV exported successfully.", "success", 3000);
  } catch (err) {
    showAlert(err.message, "danger");
  }
}

export function renderCategoryLists(categories, onDeleteCategory) {
  const expList = document.getElementById("expenseCatList");
  const incList = document.getElementById("incomeCatList");
  if (!expList || !incList) return;

  const renderInto = (container, items) => {
    if (items.length === 0) {
      container.replaceChildren(
        el("li", { className: "list-group-item text-muted small" }, "No categories yet.")
      );
      return;
    }
    container.replaceChildren(
      ...items.map((cat) =>
        el(
          "li",
          { className: "list-group-item d-flex justify-content-between align-items-center py-2" },
          el("span", {}, cat.name),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-sm btn-outline-danger py-0 px-2",
              onClick: () => onDeleteCategory(cat),
            },
            "Remove"
          )
        )
      )
    );
  };

  renderInto(expList, (categories || []).filter((c) => c.kind === "expense"));
  renderInto(incList, (categories || []).filter((c) => c.kind === "income"));
}

export async function handleCategorySubmit(event, onCreated) {
  event.preventDefault();
  setInlineError("catFormError", "");

  const nameInput = document.getElementById("catName");
  const kindSelect = document.getElementById("catKind");
  const name = nameInput.value.trim();
  const kind = kindSelect.value;

  if (!name) {
    setInlineError("catFormError", "Category name is required.");
    return;
  }

  try {
    await apiFetch("/api/categories", { method: "POST", body: { name, kind } });
    nameInput.value = "";
    showAlert(`Category "${name}" added.`, "success");
    await onCreated();
  } catch (err) {
    setInlineError("catFormError", err.message);
  }
}

export async function deleteCategory(cat, onDeleted) {
  const ok = window.confirm(
    `Remove "${cat.name}"? Linked transactions will become Uncategorized and budgets for this category will be deleted.`
  );
  if (!ok) return;
  try {
    await apiFetch(`/api/categories/${cat.id}`, { method: "DELETE" });
    showAlert(`Category "${cat.name}" removed.`, "success");
    await onDeleted();
  } catch (err) {
    showAlert(err.message, "danger");
  }
}
