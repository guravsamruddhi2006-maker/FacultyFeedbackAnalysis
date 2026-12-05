import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "@playwright/test";

async function loginFaculty(page: Page, email = "alpha@test.local") {
  await page.goto("/login");
  await page.getByRole("button", { name: "Faculty", exact: true }).click();
  await page.locator("#identifier").fill(email);
  await page.locator("#password").fill("Test@12345");
  await page.getByRole("button", { name: /Sign in as Faculty/i }).click();
  await expect(page).toHaveURL(/\/faculty/, { timeout: 20000 });
}

async function openCompletion(page: Page) {
  await page.goto("/faculty/completion");
  await expect(
    page.getByRole("heading", { name: "Completion tracker" }),
  ).toBeVisible({ timeout: 30000 });
}

test.describe("Faculty completion tracker (isolated test database)", () => {
  test("shows roster counts and only the students who have not submitted", async ({ page }) => {
    await loginFaculty(page);
    await openCompletion(page);

    await expect(
      page.getByText("Students Who Have Not Submitted Feedback"),
    ).toBeVisible();
    await expect(page.getByText("1 / 4 (25.0%)")).toBeVisible();
    await expect(page.getByText("1 / 4 (25.0%)")).toHaveCount(1);

    const pendingRows = page.locator("tbody tr");
    await expect(pendingRows).toHaveCount(3);

    const secondRow = pendingRows.filter({ hasText: "4UB26CS002" });
    await expect(secondRow).toContainText("Second Student");
    await expect(secondRow).toContainText("Computer Science and Engineering");
    await expect(secondRow).toContainText("Semester 5");
    await expect(secondRow).toContainText("CS501 — Data Structures");

    // The student who submitted must never appear in completion tracking.
    await expect(page.getByText("4UB26CS001")).toHaveCount(0);
  });

  test("reviews the pending list before copying it", async ({ page }) => {
    await loginFaculty(page);
    await openCompletion(page);

    const review = page.getByRole("button", { name: /Review pending list/i });
    await expect(review).toHaveAttribute("aria-expanded", "false");
    await review.click();

    const preview = page.getByLabel("Pending list preview");
    await expect(preview).toBeVisible();
    await expect(preview).toHaveValue(/Students Who Have Not Submitted Feedback/);
    await expect(preview).toHaveValue(/contains student names and USNs/);
    await expect(preview).toHaveValue(/4UB26CS002 — Second Student/);
    await expect(preview).not.toHaveValue(/4UB26CS001/);

    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.getByRole("button", { name: "Copy pending list" }).click();
    await expect(
      page.getByText("Pending list copied. Review it before sharing."),
    ).toBeVisible();
  });

  test("downloads the PDF and CSV for the owned subject", async ({ page }) => {
    await loginFaculty(page);
    await openCompletion(page);

    const [pdf] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: /Download pending PDF/i }).click(),
    ]);
    expect(pdf.suggestedFilename()).toContain("feedback-completion-CS501");
    expect(pdf.suggestedFilename()).toMatch(/\.pdf$/);

    const [csv] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: /Download CSV/i }).click(),
    ]);
    expect(csv.suggestedFilename()).toContain("feedback-completion-CS501");
    expect(csv.suggestedFilename()).toMatch(/\.csv$/);

    const csvPath = await csv.path();
    expect(csvPath).not.toBeNull();
    const csvBody = await readFile(csvPath as string, "utf8");
    expect(csvBody).toContain("FacultyInsight - Student Feedback Completion Report");
    expect(csvBody).not.toContain("FacultyInsight AI");
  });

  test("WhatsApp opens a prepared aggregate reminder without identities", async ({ page }) => {
    await page.addInitScript(() => {
      const target = window as Window & { __openedUrls?: string[] };
      target.__openedUrls = [];
      target.open = ((url?: string | URL) => {
        target.__openedUrls?.push(String(url ?? ""));
        return null;
      }) as typeof window.open;
    });

    await loginFaculty(page);
    await openCompletion(page);

    await page.getByRole("button", { name: /Share reminder on WhatsApp/i }).click();

    const opened = await page.evaluate(
      () => (window as Window & { __openedUrls?: string[] }).__openedUrls ?? [],
    );
    expect(opened).toHaveLength(1);
    expect(opened[0]).toMatch(/^https:\/\/wa\.me\/\?text=/);
    const message = decodeURIComponent(opened[0].split("text=")[1]);
    expect(message).toContain("CS501");
    expect(message).toContain("1 of 4 enrolled students");
    expect(message).not.toMatch(/4UB\d/i);
  });

  test("shows explicit empty states for no roster and a fully submitted class", async ({ page }) => {
    await loginFaculty(page);
    await openCompletion(page);

    await page.getByLabel("Subject").selectOption("CS503");
    await expect(
      page.getByText("No enrolled students on the verified roster"),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Download pending PDF/i }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /Review pending list/i }),
    ).toHaveCount(0);

    await page.getByLabel("Subject").selectOption("CS504");
    await expect(page.getByText("Everyone has submitted")).toBeVisible();
    await expect(page.getByText("2 / 2 (100.0%)")).toBeVisible();
  });

  test("another faculty member cannot see or export this subject", async ({ page }) => {
    await loginFaculty(page, "beta@test.local");
    await openCompletion(page);

    const options = await page.getByLabel("Subject").locator("option").allTextContents();
    expect(options.join(" ")).toContain("CS502");
    expect(options.join(" ")).not.toContain("CS501");

    const result = await page.evaluate(async () => {
      const token = localStorage.getItem("facultyinsight.token");
      const response = await fetch(
        "/api/faculty/me/completion?subject_code=CS501&academic_year=2026-27&semester_number=5",
        { headers: { Authorization: `Bearer ${token}` } },
      );
      return { status: response.status, body: await response.text() };
    });
    expect(result.status).toBe(404);
    expect(result.body).not.toContain("Second Student");
    expect(result.body).not.toContain("4UB26CS002");
  });
});
