// Names for codes the API returns, and the small pieces used everywhere.

const NAMES: Record<string, string> = {
  detected: "Needs investigation",
  investigating: "Investigating",
  diagnosed: "Diagnosed",
  escalated: "Needs a person",
  awaiting_approval: "Waiting for approval",
  remediating: "Repairing",
  verifying: "Verifying",
  resolved: "Resolved",
  load_not_started: "The load never started",
  load_failed: "The load failed",
  loaded_rows_missing: "Loaded rows are missing",
  duplicate_load: "Rows were loaded twice",
  missing_required_values: "A required value is missing",
  business_change: "The business really changed",
  unknown: "Unknown cause",
  reload_days: "Load these days again from the source data",
  confirm_business_change: "Confirm a real business change",
  action_proposed: "Proposed an action",
  action_approved: "Approved the action",
  action_rejected: "Rejected the action",
  action_expired: "The action had expired",
  repair_applied: "Repair applied",
  incident_resolved: "Incident resolved",
  incident_escalated: "Incident escalated",
  no_safe_repair: "No safe repair",
  get_incident_alerts: "Alerts",
  check_data_quality: "Data quality",
  get_pipeline_runs: "Pipeline runs",
  get_pipeline_logs: "Pipeline logs",
  get_metric_history: "Metric history",
  search_runbooks: "Runbook search",
};
export const name = (code: string) =>
  NAMES[code] ?? code.charAt(0).toUpperCase() + code.slice(1).replaceAll("_", " ");

export const day = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" });
export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

const TONE: Record<string, string> = {
  critical: "critical",
  warning: "warning",
  escalated: "critical",
  failed: "critical",
  rejected: "critical",
  detected: "warning",
  awaiting_approval: "warning",
  resolved: "good",
  succeeded: "good",
};
const ICON: Record<string, string> = { critical: "●", warning: "▲", good: "✓", plain: "○" };

/** Always an icon and a word, so color is never the only signal. */
export function Badge({ code }: { code: string }) {
  const tone = TONE[code] ?? "plain";
  return (
    <span className={`badge ${tone}`}>
      <span aria-hidden="true">{ICON[tone]}</span> {name(code)}
    </span>
  );
}
