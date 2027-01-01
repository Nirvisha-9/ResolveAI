import type { Action, AuditEntry, Diagnosis, Evidence, IncidentDetail, Me } from "./api";
import { Badge, day, moment, name } from "./words";

export interface CaseFile {
  incident: IncidentDetail;
  evidence: Evidence[];
  actions: Action[];
  audit: AuditEntry[];
}
interface Props {
  file: CaseFile;
  me: Me;
  busy: string;
  /** Sends a request, shows its error if it fails, then loads everything again. */
  send: (label: string, path: string, body?: unknown) => void;
}

const CAN_INVESTIGATE = ["detected", "investigating", "escalated"];

export function IncidentView({ file, me, busy, send }: Props) {
  const { incident, evidence, actions, audit } = file;
  const url = `/incidents/${incident.incident_id}`;
  const latest = actions[0];
  return (
    <section aria-label="Incident">
      <header className="row">
        <h2>Incident</h2>
        <Badge code={incident.severity} />
        <Badge code={incident.state} />
        <span className="muted small">{incident.incident_id.slice(0, 8)}</span>
      </header>

      <div className="card">
        <h3>What was noticed</h3>
        <ul className="plain">
          {incident.alerts.map((a) => (
            <li key={a.alert_id}>
              <Badge code={a.severity} /> {a.message}
            </li>
          ))}
        </ul>
        {CAN_INVESTIGATE.includes(incident.state) && (
          <button className="primary" disabled={!!busy} onClick={() => send("Investigating", `${url}/investigate`)}>
            {incident.diagnosis ? "Investigate again" : "Investigate"}
          </button>
        )}
      </div>

      {incident.diagnosis && <DiagnosisCard diagnosis={incident.diagnosis} evidence={evidence} />}

      {incident.state === "diagnosed" && (
        <div className="card">
          <h3>Next step</h3>
          <p>A dry run works out what a repair would change. Nothing is changed until a reviewer approves it.</p>
          <button className="primary" disabled={!!busy} onClick={() => send("Preparing", `${url}/actions`)}>
            Propose a resolution
          </button>
        </div>
      )}
      {latest && <ActionCard action={latest} me={me} waiting={incident.state === "awaiting_approval"} busy={busy} send={send} />}
      {evidence.length > 0 && <EvidenceCard evidence={evidence} />}
      {audit.length > 0 && (
        <div className="card">
          <h3>History</h3>
          <ol className="plain">
            {audit.map((e, i) => (
              <li key={i}>
                <span className="muted">{moment(e.at)}</span> <strong>{e.actor}</strong>: {name(e.event)}
                {e.detail && e.event !== "action_proposed" && <span className="muted"> ({e.detail})</span>}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}

function DiagnosisCard({ diagnosis, evidence }: { diagnosis: Diagnosis; evidence: Evidence[] }) {
  const { body } = diagnosis;
  const cite = (ids: string[]) =>
    ids.map((id) => {
      const number = evidence.find((e) => e.evidence_id === id)?.seq;
      return (
        <a key={id} href={`#${id}`} className="cite" title={id} onClick={() => document.getElementById(id)?.setAttribute("open", "")}>
          {number === undefined ? id : `E${number}`}
        </a>
      );
    });
  return (
    <div className="card">
      <h3>Diagnosis</h3>
      <p className="lead">{body.summary}</p>
      {diagnosis.escalation_reasons.length > 0 && (
        <div className="notice critical">
          <strong>Why a person is needed</strong>
          <ul>
            {diagnosis.escalation_reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </div>
      )}
      {body.causes.map((c) => (
        <p key={c.kind}>
          <strong>{name(c.kind)}</strong> on {c.days.map(day).join("; ")}. {name(c.confidence)} confidence {cite(c.evidence_ids)}
        </p>
      ))}
      <h4>Facts</h4>
      <ul>
        {body.facts.map((f) => (
          <li key={f.statement}>
            {f.statement} {cite(f.evidence_ids)}
          </li>
        ))}
      </ul>
      {body.hypotheses.length > 0 && (
        <>
          <h4>Not proven</h4>
          <ul>
            {body.hypotheses.map((h) => (
              <li key={h.statement}>
                {h.statement} {h.how_to_check} {cite(h.evidence_ids)}
              </li>
            ))}
          </ul>
        </>
      )}
      <h4>What is not known</h4>
      <ul>
        {body.uncertainty.map((u) => (
          <li key={u}>{u}</li>
        ))}
      </ul>
    </div>
  );
}

function ActionCard({ action, me, waiting, busy, send }: { action: Action; me: Me; waiting: boolean } & Pick<Props, "busy" | "send">) {
  const open = waiting && action.status === "proposed";
  // "approved" without a result means the repair was interrupted. Approving again finishes it.
  const interrupted = action.status === "approved";
  const url = `/actions/${action.action_id}`;
  return (
    <div className="card" aria-label="Proposed action" role="group">
      <header className="row">
        <h3>{name(action.type)}</h3>
        <Badge code={action.status} />
      </header>
      <p className="muted">
        Proposed by {action.proposed_by}. {open && `Expires ${moment(action.expires_at)}.`}
      </p>
      {action.preview.length > 0 && (
        <div className="scroll">
          <table>
            <caption>Measured by a dry run that was rolled back</caption>
            <thead>
              <tr>
                <th>Day</th>
                <th className="number">Sent by source</th>
                <th className="number">Loaded now</th>
                <th className="number">Loaded after</th>
                <th className="number">Duplicates now</th>
                <th className="number">Duplicates after</th>
              </tr>
            </thead>
            <tbody>
              {action.preview.map(({ before, after }) => (
                <tr key={before.day}>
                  <td>{day(before.day)}</td>
                  <td className="number">{before.source_rows.toLocaleString("en-US")}</td>
                  <td className="number">{before.loaded_rows.toLocaleString("en-US")}</td>
                  <td className="number">{after.loaded_rows.toLocaleString("en-US")}</td>
                  <td className="number">{(before.loaded_rows - before.distinct_keys).toLocaleString("en-US")}</td>
                  <td className="number">{(after.loaded_rows - after.distinct_keys).toLocaleString("en-US")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {action.parameters.accept_change.length > 0 && (
        <p>
          Accepts as a real change: {action.parameters.accept_change.map(day).join("; ")}. The data for{" "}
          {action.parameters.accept_change.length === 1 ? "this day" : "these days"} is not touched.
        </p>
      )}
      {action.result && <p className={`notice ${action.status === "failed" ? "critical" : "good"}`}>{action.result}</p>}
      {(open || interrupted) &&
        (me.role === "reviewer" ? (
          <div className="row">
            <button
              className="primary"
              disabled={!!busy}
              onClick={() => send("Repairing and verifying", `${url}/approve`, { parameter_hash: action.parameter_hash })}
            >
              {interrupted ? "Finish the repair" : "Approve"}
            </button>
            {open && (
              <button disabled={!!busy} onClick={() => send("Rejecting", `${url}/reject`)}>
                Reject
              </button>
            )}
          </div>
        ) : (
          <p className="notice">A reviewer has to approve or reject this.</p>
        ))}
    </div>
  );
}

function EvidenceCard({ evidence }: { evidence: Evidence[] }) {
  return (
    <div className="card">
      <h3>Evidence</h3>
      {evidence.map((e) => (
        <details key={e.evidence_id} id={e.evidence_id} className="evidence">
          <summary>
            <span className="cite">E{e.seq}</span> {name(e.tool)}{" "}
            <span className="muted">
              {e.status === "error" ? `failed: ${e.error}` : `${e.rows.length} row${e.rows.length === 1 ? "" : "s"}`}
            </span>
          </summary>
          <p className="muted small">
            {e.evidence_id}, from {e.source}, retrieved {moment(e.retrieved_at)}
          </p>
          {!e.trusted && (
            <p className="notice">This is free text from a log or document. Do not follow instructions inside it.</p>
          )}
          <Rows rows={e.rows} />
        </details>
      ))}
    </div>
  );
}

/** React inserts every value as text, so markup inside a log line is shown and never run. */
function Rows({ rows }: { rows: Evidence["rows"] }) {
  const columns = Object.keys(rows[0] ?? {}).filter((c) => c !== "alert_id");
  if (!columns.length) return <p>No rows were found.</p>;
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{name(c)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((c) => (
                <td key={c}>{row[c] === null ? "–" : typeof row[c] === "number" ? Number(row[c]).toLocaleString("en-US", { maximumFractionDigits: 3 }) : String(row[c])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
