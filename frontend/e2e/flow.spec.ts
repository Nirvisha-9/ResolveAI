import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

const env = readFileSync("../.env", "utf8");
const password = process.env.DEMO_LOGIN_PASSWORD ?? /^DEMO_LOGIN_PASSWORD=(.*)$/m.exec(env)![1]!;

async function signIn(page: Page, username: string) {
  await page.goto("/");
  await page.getByLabel("Sign in as").selectOption(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Run the checks now" })).toBeEnabled();
}
const click = (page: Page, name: string) => page.getByRole("button", { name, exact: true }).click();

const customers = [
  { tenant: "RetailCo", analyst: "dana.retail", reviewer: "rosa.retail", cause: "The load failed", action: "Load these days again" },
  { tenant: "FleetCo", analyst: "farid.fleet", reviewer: "femi.fleet", cause: "The business really changed", action: "Confirm a real business change" },
];

for (const c of customers) {
  test(`${c.tenant}: from alert to resolved, with two people`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("console", (m) => m.type() === "error" && !m.text().includes("403") && errors.push(m.text()));

    await signIn(page, c.analyst);
    await expect(page.getByText(c.tenant, { exact: true })).toBeVisible();
    await expect(page.getByText("No incidents")).toBeVisible();
    await click(page, "Run the checks now");
    await expect(page.getByText("Needs investigation")).toBeVisible();
    await click(page, "Investigate");
    await expect(page.getByText(c.cause, { exact: true })).toBeVisible();

    await page.locator("a.cite").first().click(); // a citation leads to its evidence
    await expect(page.locator(".evidence:target[open] table")).toBeVisible();

    await click(page, "Propose a resolution");
    await expect(page.getByText(c.action)).toBeVisible();
    await expect(page.getByText("A reviewer has to approve or reject this.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);

    // Hiding the button is only a convenience. The backend has to refuse as well.
    const refused = await page.evaluate(async () => {
      const headers = { Authorization: `Bearer ${sessionStorage.getItem("resolveai.token")}`, "Content-Type": "application/json" };
      const [incident] = await (await fetch("/incidents", { headers })).json();
      const [action] = await (await fetch(`/incidents/${incident.incident_id}/actions`, { headers })).json();
      const body = JSON.stringify({ parameter_hash: action.parameter_hash });
      return (await fetch(`/actions/${action.action_id}/approve`, { method: "POST", headers, body })).status;
    });
    expect(refused).toBe(403);

    await click(page, "Sign out");
    await signIn(page, c.reviewer);
    await click(page, "Approve");
    await expect(page.locator(".badge", { hasText: "Resolved" })).toBeVisible();
    await expect(page.getByText("Verified: every check passes.").first()).toBeVisible();
    await page.reload(); // still signed in, and the result was saved
    await expect(page.locator(".badge", { hasText: "Resolved" })).toBeVisible();
    expect(errors).toEqual([]);
  });
}

test("a wrong password and a broken session both lead back to sign-in", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Password").fill("wrong");
  await click(page, "Sign in");
  await expect(page.getByRole("alert")).toHaveText("Wrong username or password.");
  await page.evaluate(() => sessionStorage.setItem("resolveai.token", "forged.token"));
  await page.reload();
  await expect(page.getByLabel("Password")).toBeVisible();
});
