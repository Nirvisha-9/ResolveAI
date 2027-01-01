import { type FormEvent, useState } from "react";
import { ApiError, post, token } from "./api";

const DEMO = [
  ["dana.retail", "RetailCo analyst"],
  ["rosa.retail", "RetailCo reviewer"],
  ["farid.fleet", "FleetCo analyst"],
  ["femi.fleet", "FleetCo reviewer"],
] as const;

export function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [username, setUsername] = useState<string>(DEMO[0][0]);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const session = await post<{ access_token: string }>("/auth/demo-login", { username, password });
      token.set(session.access_token);
      onSignedIn();
    } catch (problem) {
      setError((problem as ApiError).message);
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <h1>ResolveAI</h1>
      <p>Find out why a number looks wrong, and repair it safely. This is a demonstration with synthetic data.</p>
      <form onSubmit={submit}>
        <label>
          Sign in as
          <select value={username} onChange={(e) => setUsername(e.target.value)}>
            {DEMO.map(([user, role]) => (
              <option key={user} value={user}>
                {role} ({user})
              </option>
            ))}
          </select>
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
          />
        </label>
        <p className="muted small">
          The password is <code>DEMO_LOGIN_PASSWORD</code> in your <code>.env</code> file.
        </p>
        {error && (
          <p role="alert" className="notice critical">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy}>
          Sign in
        </button>
      </form>
    </main>
  );
}
