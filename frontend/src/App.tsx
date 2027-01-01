import { useCallback, useEffect, useRef, useState } from "react";
import { type Action, type Alert, ApiError, type AuditEntry, type Evidence, get, type Incident, type IncidentDetail, type Me, type Metric, type MetricDay, post, token } from "./api";
import { type CaseFile, IncidentView } from "./IncidentView";
import { Login } from "./Login";
import { MetricChart } from "./MetricChart";
import { Badge, moment } from "./words";

export function App() {
  const [signedIn, setSignedIn] = useState(() => token.get() !== null);
  const signOut = useCallback(() => {
    token.clear();
    setSignedIn(false);
  }, []);
  return signedIn ? <Dashboard onSignOut={signOut} /> : <Login onSignedIn={() => setSignedIn(true)} />;
}

interface Data {
  me: Me;
  metrics: { metric: Metric; days: MetricDay[] }[];
  alerts: Alert[];
  incidents: Incident[];
  file: CaseFile | null;
}

async function load(days: number, chosen: string | null): Promise<Data> {
  const [me, list, alerts, incidents] = await Promise.all([
    get<Me>("/me"),
    get<Metric[]>("/metrics"),
    get<Alert[]>("/alerts"),
    get<Incident[]>("/incidents"),
  ]);
  const id = incidents.find((i) => i.incident_id === chosen)?.incident_id ?? incidents[0]?.incident_id;
  const url = `/incidents/${id}`;
  const [metrics, file] = await Promise.all([
    Promise.all(list.map(async (metric) => ({ metric, days: await get<MetricDay[]>(`/metrics/${metric.id}/history?days=${days}`) }))),
    id
      ? Promise.all([
          get<IncidentDetail>(url),
          get<Evidence[]>(`${url}/evidence`),
          get<Action[]>(`${url}/actions`),
          get<AuditEntry[]>(`${url}/audit`),
        ]).then(([incident, evidence, actions, audit]) => ({ incident, evidence, actions, audit }))
      : null,
  ]);
  return { me, metrics, alerts, incidents, file };
}

function Dashboard({ onSignOut }: { onSignOut: () => void }) {
  const [data, setData] = useState<Data | null>(null);
  const [days, setDays] = useState(28);
  const [chosen, setChosen] = useState<string | null>(null);
  const [busy, setBusy] = useState("Loading");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const newest = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++newest.current;
    const result = await load(days, chosen);
    if (mine === newest.current) setData(result); // a slower, older answer must not replace a newer one
  }, [days, chosen]);

  const run = useCallback(
    async (label: string, work: () => Promise<void>) => {
      setBusy(label);
      setError("");
      setNote("");
      try {
        await work();
      } catch (problem) {
        if (problem instanceof ApiError && problem.status === 401) return onSignOut();
        setError((problem as Error).message);
      }
      setBusy("");
    },
    [onSignOut],
  );

  useEffect(() => {
    void run("Loading", refresh);
  }, [run, refresh]);

  const send = (label: string, path: string, body?: unknown) =>
    void run(label, async () => {
      try {
        await post(path, body);
      } finally {
        await refresh(); // a refused request can change the incident too, for example by escalating it
      }
    });

  const detect = () =>
    void run("Checking", async () => {
      const found = await post<{ alerts: number }>("/detection-runs");
      await refresh();
      setNote(found.alerts ? `${found.alerts} check${found.alerts === 1 ? "" : "s"} raised an alert.` : "Every check passes.");
    });

  const message = error || note || (busy && `${busy}…`);
  return (
    <>
      <header className="top">
        <strong>ResolveAI</strong>
        {data && (
          <>
            <span>{data.me.tenant_name}</span>
            <span className="muted push">
              {data.me.display_name}, {data.me.role}
            </span>
          </>
        )}
        <button className={data ? "" : "push"} onClick={onSignOut}>
          Sign out
        </button>
      </header>
      <main>
        <div className="row toolbar">
          <div role="group" aria-label="Time range" className="row">
            {[14, 28, 56].map((n) => (
              <button key={n} aria-pressed={days === n} onClick={() => setDays(n)}>
                {n} days
              </button>
            ))}
          </div>
          <button disabled={!!busy} onClick={detect}>
            Run the checks now
          </button>
          <p role={error ? "alert" : "status"} className={error ? "notice critical" : "muted"}>
            {message}
          </p>
        </div>
        {data && (
          <div className={busy ? "stale" : ""}>
            <div className="charts">
              {data.metrics.map(({ metric, days: history }) => (
                <section key={metric.id} className="card">
                  <h2>{metric.label}</h2>
                  <p className="muted small">{metric.definition}</p>
                  <MetricChart
                    metric={metric}
                    days={history}
                    alertDays={new Set(data.alerts.filter((a) => a.check_id === `metric:${metric.id}` && a.subject_day).map((a) => a.subject_day!))}
                  />
                </section>
              ))}
            </div>
            {data.incidents.length > 1 && (
              <nav aria-label="Incidents" className="row">
                {data.incidents.map((i) => (
                  <button
                    key={i.incident_id}
                    aria-pressed={i.incident_id === data.file?.incident.incident_id}
                    onClick={() => setChosen(i.incident_id)}
                  >
                    {i.incident_id.slice(0, 8)}, {moment(i.opened_at)} <Badge code={i.state} />
                  </button>
                ))}
              </nav>
            )}
            {data.file ? (
              <IncidentView file={data.file} me={data.me} busy={busy} send={send} />
            ) : (
              <div className="card">
                <h2>No incidents</h2>
                <p>Run the checks to look for problems in the latest data.</p>
              </div>
            )}
          </div>
        )}
      </main>
    </>
  );
}
