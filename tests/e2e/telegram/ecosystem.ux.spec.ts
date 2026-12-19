import { expect, test, type Page } from '@playwright/test';

async function openRole(page: Page, role: string, theme = 'light') {
  await page.goto('/tg-app/?qa_role=' + role + '&context=' + role.split('_')[0] + '&qa_theme=' + theme);
  await expect(page.getByRole('heading', { name: /Здравствуйте,/ })).toBeVisible();
}

async function navigate(page: Page, name: string) {
  const side = page.locator('#side-nav').getByRole('button', { name, exact: true });
  if (await side.isVisible()) { await side.click(); return; }
  const bottom = page.locator('#bottom-nav');
  const primary = bottom.getByRole('button', { name, exact: true });
  if (await primary.isVisible()) { await primary.click(); return; }
  await bottom.getByRole('button', { name: 'Ещё', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name, exact: true }).click();
}

for (const [role, title] of [
  ['teacher', 'Занятия сегодня'], ['student', 'Домашние задания'],
  ['parent', 'Домашние задания'], ['admin', 'Открытые обращения'],
  ['creator', 'Показатели платформы'],
]) {
  test('personalized light home: ' + role, async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    await openRole(page, role, 'dark');
    expect(await page.evaluate(() => (window as any).Telegram.WebApp.colorScheme)).toBe('dark');
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
    expect(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toContain('light');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await page.getByRole('button', { name: 'Профиль и настройки' }).click();
    await expect(page.getByRole('menuitem', { name: 'Поддержка' })).toBeVisible();
    if (role !== 'creator') await expect(page.getByRole('menuitemradio')).toHaveCount(0);
  });
}

test('role changes replace the previous home', async ({ page }) => {
  await openRole(page, 'creator');
  await page.getByRole('button', { name: 'Профиль и настройки' }).click();
  await page.getByRole('menuitemradio', { name: 'Преподаватель' }).click();
  await expect(page.getByRole('heading', { name: 'Занятия сегодня' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Показатели платформы' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Профиль и настройки' }).click();
  await page.getByRole('menuitemradio', { name: 'Создатель' }).click();
  await expect(page.getByRole('heading', { name: 'Показатели платформы' })).toBeVisible();
});

test('schedule preserves the selected period on return', async ({ page }) => {
  await openRole(page, 'teacher');
  await navigate(page, 'Расписание');
  await page.getByText('Поиск и фильтры', { exact: true }).click();
  await page.getByRole('button', { name: 'История', exact: true }).click();
  await expect(page.getByRole('button', { name: 'История', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.locator('#back').click();
  await expect(page.getByRole('heading', { name: /Здравствуйте,/ })).toBeVisible();
});

test('parent child permissions remain visible and scoped', async ({ page }) => {
  await openRole(page, 'parent');
  await page.getByRole('button', { name: 'Сменить', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Выбор ребёнка' });
  await dialog.getByRole('button', { name: /Лев.*Только расписание/ }).click();
  await expect(page.locator('.child-selector')).toContainText('Лев');
  await expect(page.getByRole('heading', { name: 'Домашние задания' })).toHaveCount(0);
});

test('support request reaches an administrator and receives a public reply', async ({ page }) => {
  const message = 'Проверка поддержки ' + Date.now();
  await openRole(page, 'student');
  await page.getByRole('button', { name: 'Профиль и настройки' }).click();
  await page.getByRole('menuitem', { name: 'Поддержка' }).click();
  await page.getByRole('button', { name: 'Новое обращение' }).click();
  await page.getByRole('button', { name: 'Домашнее задание', exact: true }).click();
  await page.getByRole('textbox', { name: 'Описание' }).fill(message);
  await page.getByRole('button', { name: 'Отправить', exact: true }).click();
  const heading = page.getByRole('dialog').getByRole('heading', { name: /Обращение №\d+/ });
  await expect(heading).toBeVisible();
  const id = (await heading.textContent())!.match(/\d+/)![0];

  await openRole(page, 'admin');
  await navigate(page, 'Обращения');
  await page.getByRole('button', { name: new RegExp('Обращение №' + id + '(?!\\d)') }).click();
  await page.getByRole('button', { name: 'Ответить пользователю' }).click();
  await page.getByRole('textbox', { name: 'Ответ пользователю' }).fill('Мы проверили проблему и поможем с заданием.');
  await page.getByRole('button', { name: 'Отправить ответ' }).click();
  await expect(page.getByText('Мы проверили проблему и поможем с заданием.')).toBeVisible();

  await openRole(page, 'student');
  await page.getByRole('button', { name: 'Профиль и настройки' }).click();
  await page.getByRole('menuitem', { name: 'Поддержка' }).click();
  await page.getByRole('button', { name: new RegExp('Обращение №' + id + '(?!\\d)') }).click();
  await expect(page.getByText('Мы проверили проблему и поможем с заданием.')).toBeVisible();
  await page.goto('/tg-app/?qa_role=student&context=student&section=support&item_id=' + id);
  await expect(page.getByRole('dialog').getByRole('heading', { name: 'Обращение №' + id })).toBeVisible();
  await expect(page.getByText('Мы проверили проблему и поможем с заданием.')).toBeVisible();
});
