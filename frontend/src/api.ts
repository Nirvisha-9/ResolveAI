// The shapes returned by backend/src/resolveai/api/app.py, and the calls to get them.

export interface Me {
  username: string;
  display_name: string;
  tenant_id: string;
  tenant_name: string;
  role: "analyst" | "reviewer";
}
export interface Metric {
  id: string;
  label: string;
  unit: string;
  definition: string;
}
export interface MetricDay {
  day: string;
  value: number | null;
  expected: number | null;
}
export interface Alert {
  alert_id: string;
  check_id: string;
  kind: string;
  severity: string;
  subject_day: string | null;
  message: string;
}
export interface Incident {
  incident_id: string;
  state: string;
  severity: string;
  opened_at: string;
  last_detected_at: string;
}
export interface Diagnosis {
  outcome: string;
  stop_reason: string;
  escalation_reasons: string[];
  body: {
    summary: string;
    causes: { kind: string; days: string[]; confidence: string; evidence_ids: string[] }[];
    facts: { statement: string; evidence_ids: string[] }[];
    hypotheses: { statement: string; how_to_check: string; evidence_ids: string[] }[];
    uncertainty: string[];
  };
}
export interface IncidentDetail extends Incident {
  alerts: Alert[];
  diagnosis: Diagnosis | null;
}
export interface Evidence {
  evidence_id: string;
  seq: number;
  tool: string;
  arguments: Record<string, unknown>;
  source: string;
  trusted: boolean;
  status: string;
  error: string | null;
  rows: Record<string, unknown>[];
  retrieved_at: string;
}
export interface Reconciliation {
  day: string;
  source_rows: number;
  loaded_rows: number;
  distinct_keys: number;
  missing_required: number;
}
export interface Action {
  action_id: string;
  type: string;
  parameters: { reload: string[]; accept_change: string[] };
  preview: { before: Reconciliation; after: Reconciliation; rows_deleted: number; rows_inserted: number }[];
  parameter_hash: string;
  status: string;
  result: string | null;
  proposed_by: string;
  expires_at: string;
}
export interface AuditEntry {
  at: string;
  actor: string;
  event: string;
  detail: string | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const KEY = "resolveai.token";
// sessionStorage: signing in lasts until the tab is closed.
export const token = {
  get: () => sessionStorage.getItem(KEY),
  set: (value: string) => sessionStorage.setItem(KEY, value),
  clear: () => sessionStorage.removeItem(KEY),
};

export async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const current = token.get();
  if (current) headers.Authorization = `Bearer ${current}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check that it is running, then try again.");
  }
  if (!response.ok) {
    const detail = await response.json().then(
      (data) => data.detail,
      () => null,
    );
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : `The request failed (${response.status}).`,
    );
  }
  return response.json();
}
export const get = <T>(path: string) => call<T>("GET", path);
export const post = <T>(path: string, body?: unknown) => call<T>("POST", path, body);
