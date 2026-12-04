import { test, expect, Page } from '@playwright/test';

// Runs against the shell (nginx :8087) with MtaasService USE_MOCK = true.
// Credentials come from E2E_USER / E2E_PASS.
const PIPELINE = '/#/landing/agent/pipeline';

async function login(page: Page) {
  await page.goto('/');
  const cookie = page.getByRole('button', { name: /accept|agree|ok/i });
  if (await cookie.first().isVisible().catch(() => false)) {
    await cookie.first().click();
  }
  const user = page.locator('input[type="text"], input[name*="user" i]').first();
  if (await user.isVisible().catch(() => false)) {
    await user.fill(process.env.E2E_USER || '');
    await page.locator('input[type="password"]').first().fill(process.env.E2E_PASS || '');
    await page.getByRole('button', { name: /log ?in|sign ?in/i }).first().click();
  }
  await page.waitForURL(/landing/);
}

async function openMtaasTab(page: Page) {
  await page.goto(PIPELINE);
  await page.locator('.toggle-button', { hasText: 'MTaaS' }).click();
}

// "New run" is the header "+" (shared aip-header), not a button inside the tab.
async function openNewRun(page: Page) {
  await page.locator('app-aip-header').locator('button', { has: page.locator('mat-icon', { hasText: /^add$/ }) }).first().click();
}

async function expandFilters(page: Page) {
  await page.locator('.filter-panel__header').click();
}

async function pickFirstOption(page: Page, label: RegExp) {
  await page.getByLabel(label).first().click();
  await page.getByRole('option').first().click();
}

async function fillWizardToResources(page: Page) {
  await openNewRun(page);
  await page.locator('.type-card:not(.disabled)').first().click();
  await page.getByRole('button', { name: 'Next' }).first().click();
  await page.getByLabel(/run name|display name/i).first().fill('e2e-run');
  await pickFirstOption(page, /dataset/i);
  await pickFirstOption(page, /version/i);
  await page.getByRole('button', { name: 'Next' }).first().click();
  await pickFirstOption(page, /compute target/i);
}

async function setTheme(page: Page, mode: 'dark' | 'light') {
  await page.evaluate((m) => {
    document.body.classList.remove('header-dark-theme', 'header-light-theme');
    document.body.classList.add(`header-${m}-theme`);
  }, mode);
}

test.describe('MTaaS configuration & submission', () => {
  test.beforeEach(async ({ page }) => {
    test.skip(!process.env.E2E_USER, 'Set E2E_USER and E2E_PASS');
    await login(page);
    await openMtaasTab(page);
  });

  test('catalog shows template cards in the agent-pipeline card style', async ({ page }) => {
    await page.getByRole('button', { name: 'Browse templates' }).click();
    await expect(page.locator('app-aip-card').first()).toBeVisible();
    await expect(page.getByText('PyTorch Image Classifier')).toBeVisible();
  });

  test('wizard blocks Next until a template is chosen', async ({ page }) => {
    await openNewRun(page);
    await expect(page.getByRole('button', { name: 'Next' }).first()).toBeDisabled();
  });

  test('runs render in the shared grid with the filter panel collapsed by default', async ({ page }) => {
    await expect(page.locator('app-aip-grid')).toBeVisible();
    await expect(page.locator('.filter-panel__content')).toHaveCount(0);
  });

  test('state filter narrows the run list', async ({ page }) => {
    await expandFilters(page);
    await page.getByLabel('State').click();
    await page.getByRole('option', { name: /queued/i }).click();
    await expect(page.getByLabel('State')).toContainText(/queued/i);
  });

  test('submit succeeds and the new run is listed as QUEUED', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByRole('button', { name: /submit run/i }).click();
    await expect(page.locator('.mtaas-table')).toContainText(/queued/i);
  });

  test('more than the project GPU quota is blocked before submit', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByLabel('GPUs').fill('8');
    await expect(page.getByText(/exceeds the project gpu quota/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /submit run/i })).toBeDisabled();
  });

  test('GPUs within the free quota are accepted with a queue hint', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByLabel('GPUs').fill('4');
    await expect(page.getByText(/will queue until capacity/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /submit run/i })).toBeEnabled();
  });

  test('a GPU request needs a GPU type when the target lists types', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByLabel('GPU type').click();
    await page.getByRole('option', { name: '(none)' }).click();
    await expect(page.getByText(/pick a gpu type/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /submit run/i })).toBeDisabled();
  });

  test('CPU and memory reject malformed quantities', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByLabel('CPU').fill('four');
    await page.getByLabel('Memory').fill('16 gigs');
    await expect(page.getByText(/use cores like 4/i)).toBeVisible();
    await expect(page.getByText(/use a quantity like 16gi/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /submit run/i })).toBeDisabled();
  });

  test('quota card shows the expected queue position for the selected target', async ({ page }) => {
    await fillWizardToResources(page);
    await expect(page.getByText(/expected queue position/i)).toBeVisible();
    await expect(page.getByText(/priority ceiling/i)).toBeVisible();
  });

  test('priority above the target ceiling is rejected', async ({ page }) => {
    await fillWizardToResources(page);
    await page.getByLabel('Priority').fill('100');
    await expect(page.getByText(/whole number between 0 and/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /submit run/i })).toBeDisabled();
  });

  test('template card View Details opens Start run for that template', async ({ page }) => {
    await page.getByRole('button', { name: 'Browse templates' }).click();
    await page.locator('app-aip-card').first().hover();
    await page.getByRole('button', { name: 'View Details' }).first().click();
    await page.getByRole('button', { name: 'Start run' }).click();
    await expect(page.getByLabel(/run name/i)).toBeVisible();
  });

  test('clone from the row menu prefills the wizard with a copy of the run', async ({ page }) => {
    await page.locator('.aip-grid-action-btn').first().click();
    await page.getByRole('menuitem', { name: /clone as new run/i }).click();
    await expect(page.getByLabel(/run name/i)).toHaveValue(/-copy$/);
  });

  test('pagination moves between pages of runs', async ({ page }) => {
    await page.locator('app-aip-pagination .pg', { hasText: /^2$/ }).click();
    await expect(page.locator('app-aip-pagination .pg.selected-page')).toHaveText('2');
  });

  for (const mode of ['light', 'dark'] as const) {
    test(`MTaaS tab renders in ${mode} theme`, async ({ page }) => {
      await setTheme(page, mode);
      await page.screenshot({ path: `e2e/screenshots/mtaas-${mode}.png`, fullPage: true });
    });
  }
});
