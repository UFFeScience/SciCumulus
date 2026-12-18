import { expect, test, type Page } from "@playwright/test";

// e2e/serve.py records two executions of e2e/demo: demo-a (id 1) finishes, demo-b (id 2) fails on
// input line 3 twice (max_failure 2), so OAct1 and OAct2 have 11 tuples instead of 12.

async function noProblems(page: Page) {
  await expect(page.getByRole("alert")).toHaveCount(0);
}

test("the workflow list shows the demo and its last execution", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Workflows", level: 1 })).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: "demo/SciCumulus.xml" });
  await expect(row).toContainText("MAP → MAP");
  await expect(row.getByRole("link", { name: "demo-b" })).toBeVisible();
  await expect(row).toContainText("Finished with errors");
});

test("an execution's overview counts the failure and its retry", async ({ page }) => {
  await page.goto("/w/demo/e/2");
  await expect(page.getByRole("heading", { name: "demo-b" })).toBeVisible();
  await expect(page.getByText("Finished with errors").first()).toBeVisible();
  const failures = page.locator("section, .card").filter({ has: page.getByRole("heading", { name: "Failures and retries" }) });
  await expect(failures.getByText("Failed")).toHaveCount(2);
  await expect(page.getByRole("img").first()).toBeVisible();
  await noProblems(page);
});

test("the timeline draws attempts and shows one when clicked", async ({ page }) => {
  await page.goto("/w/demo/e/2/timeline");
  const chart = page.getByRole("img", { name: /Attempts over time/ });
  await expect(chart).toBeVisible();
  const bar = chart.locator("rect[fill='#dc3c3d']").first();
  const box = await bar.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await page.mouse.click(box!.x + box!.width / 2, box!.y + box!.height / 2);
  const selected = page.locator("section, .card").filter({ has: page.getByRole("heading", { name: "Selected" }) });
  await expect(selected).toContainText("Failed");
  await selected.getByRole("link", { name: "Open activation" }).click();
  await expect(page.getByText("2 of 2", { exact: true })).toBeVisible(); // attempt 2 of 2
  await expect(page.getByText("Standard output")).toBeVisible();
});

test("relations page, sort, filter and lineage", async ({ page }) => {
  await page.goto("/w/demo/e/2/relations/OAct1");
  await expect(page.getByText(/Output of act1, 11 tuples/)).toBeVisible();
  await expect(page.getByText(/No output for input/)).toBeVisible();
  await page.getByLabel("Filter").fill("t2 > 200");
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByText(/Rows 1 to \d+ of \d+/)).toBeVisible();
  await noProblems(page);

  await page.goto("/w/demo/e/2/relations/OAct2");
  await page.getByRole("button", { name: "where from?" }).first().click();
  await expect(page.getByText(/comes from/)).toBeVisible();
  await expect(page.getByText("IAct1").last()).toBeVisible();
});

test("compare explains the tuple only one execution has", async ({ page }) => {
  await page.goto("/compare?w=demo&a=1&b=2");
  await expect(page.getByText("Only in A")).toBeVisible();
  await expect(page.getByText(/ended with an error in B/)).toBeVisible();
  await expect(page.getByText("The same input in both.")).toBeVisible();
  await noProblems(page);
});

test("every saved query that SQLite can run runs", async ({ page }) => {
  await page.goto("/provenance?w=demo&e=2");
  for (const title of ["Time per activity and machine", "Activations with errors", "Retried activations", "Files written by an activity", "The final output relation"]) {
    await page.getByRole("button", { name: new RegExp(title) }).click();
    await page.getByRole("button", { name: "Run query" }).click();
    await expect(page.getByText(/\d+ rows? in \d+ ms/)).toBeVisible();
    await noProblems(page);
  }
  await expect(page.getByRole("button", { name: /Slow attempts/ })).toBeDisabled();
  await page.getByRole("cell", { name: /eactivation_attempt/ }).click();
  await page.getByRole("button", { name: "Run query" }).click();
  await expect(page.getByText(/rows in/)).toBeVisible();
});

test("the SQL box refuses to change the provenance", async ({ page }) => {
  await page.goto("/provenance?w=demo&e=2");
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.type("DELETE FROM public.eactivation");
  await page.getByRole("button", { name: "Run query" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
});

test("the editor checks a change and warns that the structure differs", async ({ page }) => {
  await page.goto("/editor/demo");
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.getByTestId("rf__node-a:act2").click();
  await page.getByRole("button", { name: "FILTER" }).click();
  await expect(page.getByText("Activity act3")).toBeVisible();
  await page.getByLabel("Command (activation)").fill("test %=T2% -gt 100");
  await expect(page.getByText("Reads back without errors.")).toBeVisible();
  await expect(page.getByText(/already has executions with another structure/)).toBeVisible();
  await expect(page.locator(".cm-content")).toContainText('type="FILTER"');
  await page.getByRole("button", { name: "Undo" }).click();
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
});

test("a run started from the interface shows up as an execution", async ({ page }) => {
  await page.goto("/?run=demo");
  await page.getByLabel("Execution tag").fill("demo-c");
  await page.getByRole("button", { name: "Run demo" }).click();
  await expect(page.getByText(/Started run \d+/)).toBeVisible();
  await page.goto("/executions?w=demo");
  const row = page.getByRole("row").filter({ hasText: "demo-c" });
  await expect(row).toContainText("Finished", { timeout: 20_000 });
});
