import { formatCurrency } from "./utils.js";

const PALETTE = [
  "#0d6efd",
  "#dc3545",
  "#198754",
  "#fd7e14",
  "#6f42c1",
  "#20c997",
  "#0dcaf0",
  "#d63384",
  "#6c757d",
  "#ffc107",
];

let categoryChart = null;
let trendChart = null;

function toAmount(entry, numKey, strKey, paiseKey) {
  if (entry[numKey] !== undefined) return Number(entry[numKey]);
  if (entry[strKey] !== undefined) return Number(entry[strKey]);
  if (entry[paiseKey] !== undefined) return Number(entry[paiseKey]) / 100;
  return 0;
}

function normalizeBreakdown(overview) {
  const raw =
    overview?.summary?.expense_by_category ||
    overview?.category_breakdown ||
    overview?.summary?.category_breakdown ||
    overview?.summary?.by_category ||
    overview?.summary?.categories ||
    overview?.breakdown ||
    [];

  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      const value =
        item.total_num !== undefined
          ? Number(item.total_num)
          : item.amount_num !== undefined
            ? Number(item.amount_num)
            : item.total !== undefined
              ? Number(item.total)
              : item.amount !== undefined
                ? Number(item.amount)
                : item.value !== undefined
                  ? Number(item.value)
                  : item.total_paise !== undefined
                    ? Number(item.total_paise) / 100
                    : item.amount_paise !== undefined
                      ? Number(item.amount_paise) / 100
                      : 0;
      return {
        label: item.category_name || item.category || item.name || "Uncategorized",
        value,
      };
    })
    .filter((x) => Number.isFinite(x.value) && x.value > 0);
}

function normalizeTrend(overview) {
  const raw = overview?.trend || overview?.monthly_trend || [];
  if (Array.isArray(raw)) {
    return {
      labels: raw.map((x) => x.label || x.month || ""),
      income: raw.map((x) => toAmount(x, "income_num", "income", "income_paise")),
      expense: raw.map((x) => toAmount(x, "expense_num", "expense", "expense_paise")),
    };
  }
  return { labels: [], income: [], expense: [] };
}

export function renderKpis(overview) {
  const summary = overview?.summary || overview || {};
  const income = toAmount(summary, "income_num", "income", "income_paise");
  const expense = toAmount(summary, "expense_num", "expense", "expense_paise");
  const net =
    summary.balance !== undefined || summary.balance_paise !== undefined || summary.net !== undefined
      ? Number(
          summary.balance_num ??
            summary.net_num ??
            summary.balance ??
            summary.net ??
            Number(summary.balance_paise ?? summary.net_paise ?? 0) / 100
        )
      : income - expense;

  const count = summary.transaction_count ?? summary.count ?? summary.tx_count ?? 0;

  const elIncome = document.getElementById("kpiIncome");
  const elExpense = document.getElementById("kpiExpense");
  const elNet = document.getElementById("kpiNet");
  const elCount = document.getElementById("kpiCount");
  const elSavings = document.getElementById("kpiSavingsRate");

  if (elIncome) elIncome.textContent = formatCurrency(income);
  if (elExpense) elExpense.textContent = formatCurrency(expense);
  if (elNet) {
    elNet.textContent = formatCurrency(net);
    elNet.classList.toggle("text-success", net >= 0);
    elNet.classList.toggle("text-danger", net < 0);
  }
  if (elCount) elCount.textContent = String(count);
  if (elSavings) {
    if (income > 0) {
      const rate = ((income - expense) / income) * 100;
      elSavings.textContent = `${rate.toFixed(1)}% savings rate`;
      elSavings.className = rate >= 0 ? "small text-success" : "small text-danger";
    } else {
      elSavings.textContent = "No income logged";
      elSavings.className = "small text-muted";
    }
  }
}

export function renderCharts(overview) {
  if (typeof window.Chart === "undefined") {
    for (const [canvasId, emptyId] of [["categoryChart", "categoryChartEmpty"], ["trendChart", "trendChartEmpty"]]) {
      const cv = document.getElementById(canvasId);
      const em = document.getElementById(emptyId);
      if (cv) cv.classList.add("d-none");
      if (em) {
        em.textContent = "Chart library failed to load. Check your connection and refresh.";
        em.classList.remove("d-none");
      }
    }
    return;
  }

  const catCanvas = document.getElementById("categoryChart");
  const catEmpty = document.getElementById("categoryChartEmpty");
  const slices = normalizeBreakdown(overview);

  if (categoryChart) {
    categoryChart.destroy();
    categoryChart = null;
  }

  if (catCanvas && catEmpty) {
    if (slices.length === 0) {
      catCanvas.classList.add("d-none");
      catEmpty.classList.remove("d-none");
    } else {
      catCanvas.classList.remove("d-none");
      catEmpty.classList.add("d-none");
      categoryChart = new window.Chart(catCanvas, {
        type: "doughnut",
        data: {
          labels: slices.map((s) => s.label),
          datasets: [
            {
              data: slices.map((s) => s.value),
              backgroundColor: slices.map((_, idx) => PALETTE[idx % PALETTE.length]),
              borderWidth: 2,
              borderColor: "#ffffff",
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: "62%",
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 12, padding: 12 } },
            tooltip: {
              callbacks: {
                label: (ctx) => `${ctx.label}: ${formatCurrency(ctx.parsed)}`,
              },
            },
          },
        },
      });
    }
  }

  const trendCanvas = document.getElementById("trendChart");
  const trendEmpty = document.getElementById("trendChartEmpty");
  const trend = normalizeTrend(overview);
  const hasTrendData =
    trend.labels.length > 0 &&
    (trend.income.some((v) => v > 0) || trend.expense.some((v) => v > 0));

  if (trendChart) {
    trendChart.destroy();
    trendChart = null;
  }

  if (trendCanvas && trendEmpty) {
    if (!hasTrendData) {
      trendCanvas.classList.add("d-none");
      trendEmpty.classList.remove("d-none");
    } else {
      trendCanvas.classList.remove("d-none");
      trendEmpty.classList.add("d-none");
      trendChart = new window.Chart(trendCanvas, {
        type: "bar",
        data: {
          labels: trend.labels,
          datasets: [
            {
              label: "Income",
              data: trend.income,
              backgroundColor: "rgba(25, 135, 84, 0.85)",
              borderRadius: 6,
            },
            {
              label: "Expenses",
              data: trend.expense,
              backgroundColor: "rgba(220, 53, 69, 0.85)",
              borderRadius: 6,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: "index", intersect: false },
          scales: {
            y: {
              beginAtZero: true,
              ticks: {
                callback: (val) => `₹${Number(val).toLocaleString("en-IN")}`,
              },
            },
          },
          plugins: {
            legend: { position: "bottom" },
            tooltip: {
              callbacks: {
                label: (ctx) => `${ctx.dataset.label}: ${formatCurrency(ctx.parsed.y)}`,
              },
            },
          },
        },
      });
    }
  }
}
