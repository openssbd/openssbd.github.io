const monitoring = document.getElementById("monitoring");
const serviceList = document.getElementById("service-list");
const observation = document.getElementById("observation");
const maxAgeMs = 90 * 60 * 1000;
const utcTimestamp = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/;
const labels = new Map([
  ["reachable", "Reachable"],
  ["degraded", "Degraded"],
  ["unreachable", "Unreachable"],
  ["unknown", "Unknown"],
]);

function serviceName(service) {
  try {
    const url = new URL(service.url);
    if (url.protocol === "http:" || url.protocol === "https:") {
      const link = document.createElement("a");
      link.href = url.href;
      link.textContent = service.name;
      return link;
    }
  } catch {
    // A missing or malformed URL leaves the service name as plain text.
  }
  return document.createTextNode(service.name);
}

function showReport(services, observedAt) {
  const remainingMs = observedAt + maxAgeMs - Date.now();
  const stale = remainingMs < 0;
  const rows = services.map((service) => {
    const status = !stale && labels.has(service.status) ? service.status : "unknown";
    const row = document.createElement("li");
    const label = document.createElement("span");
    label.className = "status-label";
    label.dataset.state = status;
    label.textContent = labels.get(status);
    row.append(serviceName(service), label);
    return row;
  });
  serviceList.replaceChildren(...rows);
  serviceList.hidden = false;

  const date = new Date(observedAt);
  const time = document.createElement("time");
  time.dateTime = date.toISOString();
  time.textContent = new Intl.DateTimeFormat("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(date) + " UTC";
  observation.replaceChildren(stale ? "Last observation (stale) · " : "Observed ", time);

  if (!stale) {
    window.setTimeout(() => showReport(services, observedAt), Math.min(remainingMs + 1, maxAgeMs));
  }
}

async function loadReport() {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 10000);
  observation.textContent = "Loading the latest observation…";
  try {
    const response = await fetch(monitoring.dataset.endpoint, {
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error("Monitoring report request failed");
    }

    const report = await response.json();
    if (!report || report.schema_version !== 1) {
      observation.textContent = "Service status unknown. Unsupported monitoring report format.";
      return;
    }

    const timestamp = report.observed_at;
    const observedAt = typeof timestamp === "string" && utcTimestamp.test(timestamp)
      ? Date.parse(timestamp)
      : NaN;
    if (!Number.isFinite(observedAt) || !Array.isArray(report.services) ||
        !report.services.length || !report.services.every(
          (service) => typeof service?.name === "string" && service.name.trim()
        )) {
      throw new Error("Invalid monitoring report");
    }
    showReport(report.services, observedAt);
  } catch {
    observation.textContent = "Service status unknown. The monitoring report is unavailable.";
  } finally {
    window.clearTimeout(timeout);
  }
}

loadReport();
