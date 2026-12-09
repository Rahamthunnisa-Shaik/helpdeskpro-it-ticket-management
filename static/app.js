document.querySelector(".nav-toggle")?.addEventListener("click", (event) => {
  const nav = document.querySelector(".main-nav");
  const open = nav.classList.toggle("open");
  event.currentTarget.setAttribute("aria-expanded", String(open));
});

setTimeout(() => {
  document.querySelectorAll(".flash-stack .alert").forEach((element) => {
    element.style.transition = "opacity .3s";
    element.style.opacity = "0";
    setTimeout(() => element.remove(), 300);
  });
}, 6000);

if (window.helpdeskCharts && window.Chart) {
  const colors = ["#4d83e8", "#7b61c9", "#e0a73b", "#35a36d", "#8491a5"];
  const shared = {
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 8, padding: 16 } }
    }
  };
  new Chart(document.getElementById("statusChart"), {
    type: "doughnut",
    data: {
      labels: ["Open", "In Progress", "Pending", "Resolved", "Closed"],
      datasets: [{ data: window.helpdeskCharts.statuses, backgroundColor: colors, borderWidth: 0 }]
    },
    options: { ...shared, cutout: "68%" }
  });
  new Chart(document.getElementById("workloadChart"), {
    type: "bar",
    data: {
      labels: window.helpdeskCharts.workloadLabels,
      datasets: [{ label: "Active tickets", data: window.helpdeskCharts.workloadValues, backgroundColor: "#4d83e8", borderRadius: 5 }]
    },
    options: {
      ...shared,
      scales: { y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: "#edf0f5" } }, x: { grid: { display: false } } },
      plugins: { legend: { display: false } }
    }
  });
}
