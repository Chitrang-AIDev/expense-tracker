import { apiFetch } from "./api.js";
import { renderCharts, renderKpis } from "./charts.js";
import {
  deleteBudget,
  handleBudgetSubmit,
  openBudgetModal,
  renderBudgets,
} from "./budgets.js";
import {
  deleteCategory,
  deleteTransaction,
  exportFilteredCsv,
  getFilterParams,
  handleCategorySubmit,
  handleTransactionSubmit,
  openTransactionModal,
  populateFilterCategories,
  populateTxModalCategories,
  renderCategoryLists,
  renderTransactions,
  updateDateRangeHint,
} from "./transactions.js";
import { debounce, getModal, showAlert } from "./utils.js";

const monthPicker = document.getElementById("monthPicker");

const state = {
  month: monthPicker?.value || monthPicker?.dataset?.defaultMonth || "",
  startDate: "",
  endDate: "",
  txType: "",
  categoryId: "",
  search: "",
  limit: 20,
  offset: 0,
  categories: [],
};

let txReqSeq = 0;
let analyticsReqSeq = 0;
let budgetReqSeq = 0;

async function loadCategories() {
  const data = await apiFetch("/api/categories");
  state.categories = data.items || [];
  if (state.categoryId && !state.categories.some((c) => String(c.id) === state.categoryId)) {
    state.categoryId = "";
  }
  populateFilterCategories(state.categories, state.categoryId);
  renderCategoryLists(state.categories, (cat) =>
    deleteCategory(cat, () => refreshAll())
  );
}

async function loadTransactions() {
  const seq = ++txReqSeq;
  updateDateRangeHint(state);
  const params = getFilterParams(state, true);
  let data;
  try {
    data = await apiFetch(`/api/transactions?${params.toString()}`);
    if (data.items.length === 0 && data.total > 0 && state.offset > 0) {
      state.offset = Math.max(0, state.offset - state.limit);
      data = await apiFetch(`/api/transactions?${getFilterParams(state, true).toString()}`);
    }
  } catch (err) {
    if (seq === txReqSeq) {
      const tbody = document.getElementById("txTableBody");
      if (tbody) {
        const td = document.createElement("td");
        td.colSpan = 6;
        td.className = "text-center text-danger py-4";
        td.textContent = err.message || "Unable to load transactions.";
        const tr = document.createElement("tr");
        tr.append(td);
        tbody.replaceChildren(tr);
      }
    }
    throw err;
  }
  if (seq !== txReqSeq) return;

  renderTransactions(data, state, {
    onEdit: (tx) => openTransactionModal({ tx, categories: state.categories }),
    onDelete: (tx) => deleteTransaction(tx, () => refreshData()),
    onPageChange: (newOffset) => {
      state.offset = newOffset;
      loadTransactions().catch((err) => showAlert(err.message, "danger"));
    },
  });
}

async function loadAnalytics() {
  const seq = ++analyticsReqSeq;
  const overview = await apiFetch(
    `/api/analytics/overview?month=${encodeURIComponent(state.month)}&months=6`
  );
  if (seq !== analyticsReqSeq) return;
  renderKpis(overview);
  renderCharts(overview);
}

async function loadBudgets() {
  const seq = ++budgetReqSeq;
  const data = await apiFetch(`/api/budgets?month=${encodeURIComponent(state.month)}`);
  if (seq !== budgetReqSeq) return;
  renderBudgets(data, {
    onAdd: () => openBudgetModal({ month: state.month, categories: state.categories }),
    onEdit: (budget) => openBudgetModal({ budget, month: state.month, categories: state.categories }),
    onDelete: (budget) => deleteBudget(budget, () => loadBudgets()),
  });
}

async function refreshData() {
  try {
    await Promise.all([loadAnalytics(), loadBudgets(), loadTransactions()]);
  } catch (err) {
    showAlert(err.message, "danger");
  }
}

async function refreshAll() {
  try {
    await loadCategories();
    await refreshData();
  } catch (err) {
    showAlert(err.message, "danger");
  }
}

function wireEvents() {
  monthPicker?.addEventListener("change", () => {
    state.month = monthPicker.value || monthPicker.dataset.defaultMonth || state.month;
    state.offset = 0;
    refreshData();
  });

  document.getElementById("btnAddTx")?.addEventListener("click", () => {
    openTransactionModal({ categories: state.categories });
  });

  const handleOpenBudget = () => openBudgetModal({ month: state.month, categories: state.categories });
  document.getElementById("btnAddBudget")?.addEventListener("click", handleOpenBudget);
  document.getElementById("btnAddBudgetInline")?.addEventListener("click", handleOpenBudget);

  document.getElementById("btnManageCategories")?.addEventListener("click", () => {
    renderCategoryLists(state.categories, (cat) => deleteCategory(cat, () => refreshAll()));
    getModal("categoriesModal")?.show();
  });

  const handleExport = () => exportFilteredCsv(state);
  document.getElementById("btnExportCsv")?.addEventListener("click", handleExport);
  document.getElementById("btnExportCsvTable")?.addEventListener("click", handleExport);

  // Filters
  document.getElementById("filterType")?.addEventListener("change", (e) => {
    state.txType = e.target.value;
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  document.getElementById("filterCategory")?.addEventListener("change", (e) => {
    state.categoryId = e.target.value;
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  const handleSearch = debounce((value) => {
    state.search = value.trim();
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });
  document.getElementById("filterSearch")?.addEventListener("input", (e) => {
    handleSearch(e.target.value);
  });

  document.getElementById("filterStartDate")?.addEventListener("change", (e) => {
    state.startDate = e.target.value;
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  document.getElementById("filterEndDate")?.addEventListener("change", (e) => {
    state.endDate = e.target.value;
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  document.getElementById("btnResetFilters")?.addEventListener("click", () => {
    state.txType = "";
    state.categoryId = "";
    state.search = "";
    state.startDate = "";
    state.endDate = "";
    state.offset = 0;
    document.getElementById("filterType").value = "";
    document.getElementById("filterCategory").value = "";
    document.getElementById("filterSearch").value = "";
    document.getElementById("filterStartDate").value = "";
    document.getElementById("filterEndDate").value = "";
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  document.getElementById("pageSizeSelect")?.addEventListener("change", (e) => {
    state.limit = Number(e.target.value) || 20;
    state.offset = 0;
    loadTransactions().catch((err) => showAlert(err.message, "danger"));
  });

  // Modals & forms
  document.getElementById("txType")?.addEventListener("change", (e) => {
    populateTxModalCategories(state.categories, e.target.value, "");
  });
  document.getElementById("txForm")?.addEventListener("submit", (e) =>
    handleTransactionSubmit(e, () => refreshData())
  );
  document.getElementById("budgetForm")?.addEventListener("submit", (e) =>
    handleBudgetSubmit(e, (savedMonth) => {
      if (savedMonth && savedMonth !== state.month) {
        state.month = savedMonth;
        if (monthPicker) monthPicker.value = savedMonth;
        return refreshData();
      }
      return loadBudgets();
    })
  );
  document.getElementById("catForm")?.addEventListener("submit", (e) =>
    handleCategorySubmit(e, () => loadCategories())
  );
}

wireEvents();
refreshAll();
