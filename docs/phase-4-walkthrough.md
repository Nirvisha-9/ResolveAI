# Phase 4 walkthrough

## Status

**Completed:** a dashboard for both customers and both roles, three API routes it needed (metrics, metric history, detection), and tests in a real browser.

**Test result:** 231 backend, 10 component and 3 browser tests passed, 0 failed. Phase 3 had 226 backend tests.

**Known gaps:** see [Limitations](../README.md#limitations).

**Setup:** see [Run it](../README.md#run-it).

## What to read, in order

1. **`frontend/src/api.ts`**: the response types and one `call` function. Every request goes through it, so the token and the error handling are in one place.
2. **`frontend/src/App.tsx`**: `load` fetches everything the page shows. After each action the page loads again instead of guessing the new state, because the server decides it. `newest` discards an answer that arrives after a later one, which prevents a **race condition**.
3. **`frontend/src/IncidentView.tsx`**: what can be done in each state. React inserts values as text, so HTML inside a log line is displayed and never run. This prevents **cross-site scripting (XSS)**.
4. **`frontend/src/MetricChart.tsx`**: a chart in plain SVG. `segments` breaks the line on a day without data, because a gap and a zero mean different things.
5. **`backend/src/resolveai/api/app.py`**, at the end: the built files are served last, after all API routes. The **content security policy** header tells the browser to run only scripts from this server.
6. **`frontend/e2e/flow.spec.ts`**: the whole flow with two people, for both customers.

## Try it yourself

Predict the answer before running anything.

1. Sign in as `dana.retail`, open the browser's developer tools, and change the token in session storage by one character. Reload. What happens, and which file decides it?
2. Open the same waiting action in two tabs as a reviewer. Reject it in one, then approve it in the other. What does the second tab show?
3. In `segments`, treat `null` as `0` and run `npm test`. What would a finance user conclude from that chart?

## Interview questions to prepare

- The analyst does not see the Approve button. Is that security? What is?
- How does the dashboard make sure that the reviewer approves exactly what they saw?
- A log line contains a script tag. What happens in the browser?
- Where is the session token stored, and what is the risk? What is the alternative?
- Why does the page load everything again after an action?
- What do the browser tests cover that the component tests cannot?
