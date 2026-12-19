import { createHmac, randomUUID } from 'node:crypto';
import { expect, test, type Page, type Route } from '@playwright/test';

const ids = {teacher:101, student:102, parent:103, admin:104, creator:105};
type Role = keyof typeof ids;

test('local review launcher opens each synthetic role', async ({page, request}) => {
  for (const label of ['Преподаватель','Ученик','Родитель','Администратор','Создатель']) {
    await page.goto('/tg-app/qa-review/');
    await page.getByRole('link',{name:label,exact:true}).click();
    await expect(page.locator('#side-role')).toHaveText(label);
  }
  const denied = await request.get('/tg-app/qa-review/',{headers:{Host:'example.invalid'}});
  expect(denied.status()).toBe(403);
});

function proof(role: Role) {
  const fields: Record<string,string> = {auth_date:String(Math.floor(Date.now()/1000)),
    query_id:randomUUID(), user:JSON.stringify({id:10000+ids[role]})};
  const check = Object.keys(fields).sort().map(k => `${k}=${fields[k]}`).join('\n');
  const secret = createHmac('sha256','WebAppData').update('synthetic-telegram-token').digest();
  fields.hash = createHmac('sha256',secret).update(check).digest('hex');
  return new URLSearchParams(fields).toString();
}

async function openRole(page: Page, role: Role, query = '') {
  await page.addInitScript(({initData}) => {
    (window as any).Telegram = {WebApp:{initData,colorScheme:'light',ready(){},expand(){},onEvent(){},
      setHeaderColor(){},setBackgroundColor(){},BackButton:{show(){},hide(){},onClick(fn: () => void){
        (window as any).__telegramBack = fn;
      }}}};
  }, {initData:proof(role)});
  await page.route('**/static/js/vendor/telegram-web-app.js', route => route.fulfill({contentType:'text/javascript',body:''}));
  await page.goto('/tg-app/' + query);
  await expect(page.getByRole('heading',{name:/Здравствуйте,/})).toBeVisible();
}

async function openNavigation(page: Page, name: string) {
  if (name === 'Настройки') {
    await page.getByRole('button',{name:'Профиль и настройки'}).click();
    await page.getByRole('menuitem',{name}).click();
    return;
  }
  const side = page.locator('#side-nav').getByRole('button',{name,exact:true});
  if (await side.isVisible()) { await side.click(); return; }
  const bottom = page.locator('#bottom-nav');
  const alias = name === 'Домашние задания' ? 'Задания' : name;
  for (const label of [...new Set([name,alias])]) {
    const primary = bottom.getByRole('button',{name:label,exact:true});
    if (await primary.isVisible()) { await primary.click(); return; }
  }
  await bottom.getByRole('button',{name:'Ещё',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name,exact:true}).click();
}

test('student submits and teacher publishes through the platform', async ({page, browser}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'student');
  const dropped = new Set<string>();
  await page.route('**/tg-app/api/workspace/command', async route => {
    const action = route.request().postDataJSON().action;
    if (['work.start','work.save','work.submit'].includes(action) && !dropped.has(action)) {
      dropped.add(action);
      const response = await route.fetch();
      expect((await response.json()).ok).toBeTruthy();
      await route.abort('failed');
    } else await route.continue();
  });
  await openNavigation(page,'Домашние задания');
  await page.getByRole('button',{name:/Двоичный поиск в массиве/}).click();
  await page.getByRole('button',{name:'Начать работу'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await page.getByRole('textbox',{name:'Ответ'}).fill('Сортировка сравнивает элементы.');
  await page.getByRole('button',{name:'Сохранить черновик'}).click();
  await expect(page.getByRole('status')).toContainText('Черновик сохранён');
  let uploadedName = '', concurrentUpload = false;
  await page.route('**/tg-app/api/workspace/work/*/upload', async route => {
    if (!uploadedName) {
      const response = await route.fetch();
      uploadedName = (await response.json()).file.filename;
      await route.abort('failed');
    } else if (concurrentUpload) {
      concurrentUpload = false;
      const response = await route.fetch();
      expect((await response.json()).ok).toBeTruthy();
      const status = await page.evaluate(async () => {
        const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
        const headers = {Authorization:'Bearer '+token,'Content-Type':'application/json'};
        const read = async (data: object) => (await fetch('/tg-app/api/workspace',
          {method:'POST',headers,body:JSON.stringify({context:'student',...data})})).json();
        const list = await read({section:'homework'});
        const item = list.items.find((entry: any) => entry.title === 'Двоичный поиск в массиве');
        const work = await read({section:'work_detail',assignment_id:item.id,submission_id:item.submission_id});
        return (await fetch('/tg-app/api/workspace/command',{method:'POST',headers,body:JSON.stringify({
          context:'student',action:'work.save',data:{id:work.id,version:work.version,
            answers:{[work.tasks[0].id]:'Ответ с другого устройства'}}})})).status;
      });
      expect(status).toBe(200);
      await route.fulfill({response});
    } else await route.continue();
  });
  const file = {name:'notes.txt',mimeType:'text/plain',buffer:Buffer.from('QA attachment')};
  const input = page.getByLabel('Прикрепить файл до 10 МБ');
  await input.setInputFiles(file);
  await expect(page.getByRole('status')).toContainText('Нет связи');
  const retryUpload = page.waitForResponse(r => r.url().endsWith('/upload'));
  await input.setInputFiles(file);
  expect((await (await retryUpload).json()).file.filename).toBe(uploadedName);
  await expect(page.getByRole('button',{name:'notes.txt',exact:true})).toHaveCount(1);
  const download = page.waitForEvent('download');
  await page.getByRole('button',{name:'notes.txt',exact:true}).click();
  expect((await download).suggestedFilename()).toBe('notes.txt');
  concurrentUpload = true;
  await input.setInputFiles({name:'race.txt',mimeType:'text/plain',buffer:Buffer.from('QA race')});
  await expect(page.getByRole('status')).toContainText('Данные изменились');
  await expect(page.getByRole('button',{name:'race.txt',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Закрыть',exact:true}).click();
  await page.getByRole('button',{name:/Двоичный поиск в массиве/}).click();
  await expect(page.getByRole('textbox',{name:'Ответ'})).toHaveValue('Ответ с другого устройства');
  await expect(page.getByRole('button',{name:'race.txt',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Сдать работу'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Работа отправлена');
  expect([...dropped].sort()).toEqual(['work.save','work.start','work.submit']);

  const teacher = await browser.newPage();
  await openRole(teacher,'teacher');
  await teacher.getByRole('button',{name:'Проверка',exact:true}).first().click();
  await teacher.getByRole('button',{name:/Двоичный поиск в массиве/}).click();
  await teacher.getByRole('spinbutton',{name:'Балл из 5'}).fill('4');
  await teacher.getByRole('textbox',{name:'Общий комментарий'}).fill('Хорошая работа');
  await teacher.getByRole('button',{name:'Опубликовать результат'}).click();
  await teacher.getByRole('button',{name:'Подтвердить'}).click();
  await expect(teacher.getByRole('status')).toContainText('Проверка сохранена');
  await teacher.close();
  await page.getByRole('button',{name:/Двоичный поиск в массиве/}).click();
  await expect(page.getByText('Хорошая работа')).toBeVisible();
  await expect(page.getByText(/Результат: 80/)).toBeVisible();
});

test('closing a work preserves drafts and offers recovery after a failed save', async ({page}, testInfo) => {
  const title = testInfo.project.name === 'mobile-chromium' ? 'Задачи на поиск' : 'Разбор сложности алгоритмов';
  const work = page.getByRole('button',{name:new RegExp(title)});
  await openRole(page,'student');
  await openNavigation(page,'Домашние задания');
  await work.click();
  await page.getByRole('button',{name:'Начать работу'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  const answer = page.getByRole('textbox',{name:'Ответ'});
  let failSave = true;
  await page.route('**/tg-app/api/workspace/command', async route => {
    if (failSave && route.request().postDataJSON().action === 'work.save') await route.abort('failed');
    else await route.continue();
  });
  await answer.fill('Сохранить при закрытии');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading',{name:'Черновик не сохранён'})).toBeVisible();
  await page.getByRole('button',{name:'Вернуться к ответам'}).click();
  await expect(answer).toHaveValue('Сохранить при закрытии');
  failSave = false;
  await page.getByRole('button',{name:'Закрыть',exact:true}).click();
  await expect(page.getByRole('dialog')).not.toBeVisible();
  await work.click();
  await expect(answer).toHaveValue('Сохранить при закрытии');
  failSave = true;
  await answer.fill('Не сохранять');
  await page.getByRole('button',{name:'Закрыть',exact:true}).click();
  await page.getByRole('button',{name:'Закрыть без сохранения'}).click();
  await work.click();
  await expect(answer).toHaveValue('Сохранить при закрытии');
  failSave = false;
  const updateOnOtherDevice = async (value: string) => page.evaluate(async ({title,value}) => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    const headers = {Authorization:'Bearer '+token,'Content-Type':'application/json'};
    const read = async (data: object) => (await fetch('/tg-app/api/workspace',
      {method:'POST',headers,body:JSON.stringify({context:'student',...data})})).json();
    const list = await read({section:'homework'});
    const item = list.items.find((entry: any) => entry.title === title);
    const detail = await read({section:'work_detail',assignment_id:item.id,submission_id:item.submission_id});
    return (await fetch('/tg-app/api/workspace/command',{method:'POST',headers,body:JSON.stringify({
      context:'student',action:'work.save',data:{id:detail.id,version:detail.version,
        answers:{[detail.tasks[0].id]:value}}})})).status;
  }, {title,value});
  expect(await updateOnOtherDevice('Ответ с другого устройства')).toBe(200);
  await answer.fill('Локальный ответ');
  await page.getByRole('button',{name:'Закрыть',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Черновик не сохранён'})).toBeVisible();
  await expect(page.getByText('Данные изменились. Обновите раздел.')).toBeVisible();
  await page.getByRole('button',{name:'Сравнить ответы'}).click();
  await expect(page.getByText('Ответ с другого устройства',{exact:true})).toBeVisible();
  await expect(page.getByText('Локальный ответ',{exact:true})).toBeVisible();
  expect(await updateOnOtherDevice('Более свежий ответ')).toBe(200);
  await page.getByRole('button',{name:'Заменить эти ответы моими'}).click();
  await expect(page.getByText('Более свежий ответ',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Заменить эти ответы моими'}).click();
  await expect(answer).toHaveValue('Локальный ответ');
});

test('teacher assigns work with a description and confirms the deadline', async ({page}) => {
  await openRole(page,'teacher');
  await openNavigation(page,'Домашние задания');
  await page.getByRole('button',{name:'Создать',exact:true}).click();
  const form = page.getByRole('dialog');
  await form.getByLabel('Название работы').fill('QA: новая работа');
  await form.getByLabel('Описание').fill('Разберите алгоритм по шагам');
  await form.getByRole('button',{name:/Илья Морозов/}).click();
  await form.getByRole('button',{name:/Задача №/}).first().click();
  await form.getByRole('button',{name:'Подготовить назначение'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Некоторые задания уже выдавались');
  await expect(form.getByLabel('Описание')).toHaveValue('Разберите алгоритм по шагам');
  await form.getByRole('button',{name:'Илья Морозов ×'}).click();
  await form.getByRole('button',{name:'Лев Соколов'}).click();
  await form.getByRole('button',{name:'Подготовить назначение'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Работа назначена');
  await page.getByRole('button',{name:/QA: новая работа/}).click();
  await expect(page.getByText('Разберите алгоритм по шагам')).toBeVisible();
  await form.getByRole('button',{name:'Изменить срок'}).click();
  const deadline = form.getByLabel(/Новый срок/);
  const next = new Date(Date.parse((await deadline.inputValue()) + 'T12:00:00Z') + 86400000 * 2);
  await deadline.fill(next.toISOString().slice(0,10));
  await form.getByRole('button',{name:'Подготовить изменение'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Срок изменён');
});

test('teacher schedule and student context survive navigation', async ({page}) => {
  await openRole(page,'teacher');
  await page.getByRole('button',{name:'Ученики',exact:true}).first().click();
  await page.getByRole('button',{name:/Илья Морозов/}).click();
  await page.getByRole('button',{name:'Домашние задания ученика'}).click();
  await expect(page.getByRole('button',{name:/Двоичный поиск в массиве/})).toBeVisible();
  await page.getByRole('button',{name:'Назад',exact:true}).first().click();
  await page.getByRole('button',{name:'Расписание',exact:true}).first().click();
  await page.getByRole('button',{name:'Предстоящие'}).click();
  await page.getByRole('button',{name:/Поиск в отсортированном массиве/}).click();
  await page.getByRole('button',{name:'Отменить урок'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Урок отменён');
});

test('list sorting retains the selected period and homework filter', async ({page}) => {
  await openRole(page,'teacher');
  await openNavigation(page,'Расписание');
  await page.getByRole('button',{name:'Предстоящие'}).click();
  const schedule = page.waitForResponse(r => r.url().endsWith('/api/workspace') &&
    r.request().postDataJSON()?.section === 'schedule' && r.request().postDataJSON()?.sort === 'title');
  await page.getByRole('group',{name:'Сортировка'}).getByRole('button',{name:'По названию'}).click();
  expect((await schedule).request().postDataJSON().period).toBe('upcoming');
  await expect(page.getByRole('button',{name:'По названию'})).toHaveAttribute('aria-pressed','true');
  await openNavigation(page,'Домашние задания');
  await page.getByRole('button',{name:'Сданы',exact:true}).click();
  const homework = page.waitForResponse(r => r.url().endsWith('/api/workspace') &&
    r.request().postDataJSON()?.section === 'homework' && r.request().postDataJSON()?.sort === 'status');
  await page.getByRole('group',{name:'Сортировка'}).getByRole('button',{name:'По статусу'}).click();
  expect((await homework).request().postDataJSON().status).toBe('review_pending');
  await expect(page.getByRole('button',{name:'Сданы',exact:true})).toHaveAttribute('aria-pressed','true');
});

test('mentor edits private student notes without overwriting another device', async ({page}) => {
  const second = await page.context().newPage();
  const parent = await page.context().newPage();
  async function openNotes(tab: Page) {
    await openRole(tab,'teacher');
    await tab.getByRole('button',{name:'Ученики',exact:true}).first().click();
    await tab.getByRole('button',{name:/Илья Морозов/}).click();
    await tab.getByRole('button',{name:'Изменить заметки'}).click();
  }
  try {
    await openNotes(page);
    await openNotes(second);
    const text = 'Личная заметка QA ' + randomUUID();
    await page.getByRole('textbox',{name:'Заметки об ученике'}).fill(text);
    await page.getByRole('button',{name:'Сохранить заметки'}).click();
    await expect(page.getByRole('status')).toContainText('Заметки сохранены');
    await second.getByRole('textbox',{name:'Заметки об ученике'}).fill('Устаревший текст');
    await second.getByRole('button',{name:'Сохранить заметки'}).click();
    await expect(second.getByRole('status')).toContainText('Заметки изменились');
    await openRole(parent,'parent');
    const denied = await parent.evaluate(async () => {
      const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
      return (await fetch('/tg-app/api/workspace/command',{method:'POST',headers:{Authorization:'Bearer '+token,
        'Content-Type':'application/json'},body:JSON.stringify({context:'parent',action:'student.notes.update',
          data:{student_id:201,text:'forbidden',version:'0'.repeat(64),confirmed:true,idempotency_key:'parent-notes-request-01'}})})).status;
    });
    expect(denied).toBe(404);
  } finally { await second.close(); await parent.close(); }
});

test('family comments are explicitly published and revoked across roles', async ({page}) => {
  await openRole(page,'teacher');
  await page.getByRole('button',{name:'Ученики',exact:true}).first().click();
  await page.getByRole('button',{name:/Илья Морозов/}).click();
  await page.getByRole('button',{name:'Комментарий родителям'}).click();
  const text = 'QA family publication ' + randomUUID();
  await page.getByLabel('Текст для родителей с полным доступом').fill(text);
  await page.getByRole('button',{name:'Опубликовать для семьи'}).click();
  await expect(page.getByRole('status')).toContainText('Комментарий опубликован');
  const parent = await page.context().newPage();
  try {
    await openRole(parent,'parent');
    await openNavigation(parent,'Комментарии для семьи');
    await parent.getByRole('button',{name:new RegExp(text)}).click();
    await expect(parent.getByRole('dialog').getByText(text,{exact:true})).toBeVisible();
    await page.getByRole('button',{name:new RegExp(text)}).click();
    await page.getByRole('button',{name:'Отозвать публикацию'}).click();
    await page.getByRole('button',{name:'Подтвердить'}).click();
    await expect(page.getByRole('status')).toContainText('Публикация отозвана');
    await parent.getByRole('button',{name:'Закрыть',exact:true}).first().click();
    await parent.reload();
    await openNavigation(parent,'Комментарии для семьи');
    await expect(parent.getByText(text,{exact:true})).toHaveCount(0);
  } finally { await parent.close(); }
});

test('student sees recorded topics and grounded recommendations', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'student');
  await page.getByRole('button',{name:'Прогресс',exact:true}).first().click();
  await expect(page.getByText('Пройденные на уроках',{exact:true})).toBeVisible();
  await expect(page.getByText('Освоенные навыки',{exact:true})).toBeVisible();
  await expect(page.getByText('Слабые навыки',{exact:true})).toBeVisible();
  await expect(page.getByText('Что повторить',{exact:true})).toBeVisible();
  await expect(page.getByText('Поиск',{exact:true}).first()).toBeVisible();
  await expect(page.getByText('40%',{exact:true}).first()).toBeVisible();
});

test('parent cannot access learning data for a schedule only child', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'parent');
  await page.getByRole('button',{name:'Дети',exact:true}).first().click();
  await expect(page.getByRole('button',{name:/Лев Соколов/})).toBeVisible();
  const status = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    return (await fetch('/tg-app/api/workspace',{method:'POST',headers:{Authorization:'Bearer '+token,
      'Content-Type':'application/json'},body:JSON.stringify({context:'parent',section:'homework',child_id:202})})).status;
  });
  expect(status).toBe(404);
});

test('parent opens a specific child from a deep link', async ({page}) => {
  await openRole(page,'parent');
  await page.goto('/tg-app/?context=parent&section=schedule&child_id=202');
  await expect(page.getByRole('button',{name:'Лев Соколов'}).first()).toBeVisible();
  await expect(page.getByRole('button',{name:/Дроби и пропорции/})).toBeVisible();
  await expect(page.getByRole('button',{name:/Поиск в отсортированном массиве/})).toHaveCount(0);
  await page.getByRole('button',{name:'История',exact:true}).click();
  await expect(page.getByText('Посещаемость за 30 дней')).toBeVisible();
  await expect(page.getByText('Пропущено: 1')).toBeVisible();
  await expect(page.getByText('Уравнения с одной переменной')).toBeVisible();
});

test('family comments exclude schedule-only children after changing sections', async ({page}) => {
  await openRole(page,'parent');
  await page.goto('/tg-app/?context=parent&section=schedule&child_id=202');
  await expect(page.getByRole('button',{name:'Лев Соколов'}).first()).toBeVisible();
  await openNavigation(page,'Комментарии для семьи');
  await expect(page.getByRole('heading',{name:'Комментарии для семьи'})).toBeVisible();
  await page.getByRole('button',{name:'Все дети',exact:true}).click();
  const chooser = page.getByRole('dialog');
  await expect(chooser.getByRole('button',{name:/Илья Морозов/})).toBeVisible();
  await expect(chooser.getByRole('button',{name:/Лев Соколов/})).toHaveCount(0);
});

test('family comment child picker offers only children with full access', async ({page}) => {
  await openRole(page,'parent');
  await openNavigation(page,'Комментарии для семьи');
  await page.getByRole('button',{name:'Все дети',exact:true}).click();
  const chooser = page.getByRole('dialog');
  await expect(chooser.getByRole('button',{name:/Илья Морозов/})).toBeVisible();
  await expect(chooser.getByRole('button',{name:/Лев Соколов/})).toHaveCount(0);
});

test('returning from family comments restores the selected child and schedule filter', async ({page}) => {
  await openRole(page,'parent');
  await page.goto('/tg-app/?context=parent&section=schedule&child_id=202');
  await expect(page.getByRole('button',{name:'Лев Соколов'}).first()).toBeVisible();
  await page.getByRole('button',{name:'История',exact:true}).click();
  await openNavigation(page,'Комментарии для семьи');
  await expect(page.getByRole('heading',{name:'Комментарии для семьи'})).toBeVisible();
  await page.getByRole('button',{name:'Назад',exact:true}).first().click();
  await expect(page.getByRole('button',{name:'Лев Соколов',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'История',exact:true})).toHaveAttribute('aria-pressed','true');
});

test('student does not see internal Telegram delivery diagnostics', async ({page}) => {
  await openRole(page,'student');
  await expect(page.getByRole('button',{name:'Доставка Telegram',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Профиль и настройки'}).click();
  await expect(page.getByRole('menuitem',{name:'Поддержка'})).toBeVisible();
});

test('student opens and downloads the exact material from a deep link', async ({page}) => {
  await openRole(page,'student');
  await page.goto('/tg-app/?context=student&section=materials&item_id=901');
  await expect(page.getByRole('heading',{name:'Шпаргалка по сортировкам'})).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button',{name:'Скачать',exact:true}).click();
  expect((await download).suggestedFilename()).toBe('материал.txt');
});

test('student opens the exact work from a digest link', async ({page}) => {
  await openRole(page,'student');
  const item = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    const response = await fetch('/tg-app/api/workspace',{method:'POST',headers:{Authorization:'Bearer '+token,
      'Content-Type':'application/json'},body:JSON.stringify({context:'student',section:'homework'})});
    const data = await response.json();
    return data.items.find((entry: any) => entry.title === 'Двоичный поиск в массиве');
  });
  expect(item).toBeTruthy();
  const query = new URLSearchParams({context:'student',section:'homework',assignment_id:String(item.id),
    submission_id:String(item.submission_id),student_id:String(item.student_id)});
  const detail = page.waitForResponse(response => response.url().endsWith('/tg-app/api/workspace') &&
    response.request().postDataJSON()?.section === 'work_detail');
  await page.goto('/tg-app/?'+query);
  const response = await detail;
  expect(response.ok()).toBeTruthy();
  expect((await response.json()).id).toBe(item.submission_id);
  await expect(page.getByRole('dialog')).toBeVisible();
});

test('teacher opens and reschedules the exact lesson from a digest link', async ({page}) => {
  await openRole(page,'teacher');
  const lesson = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    const response = await fetch('/tg-app/api/workspace',{method:'POST',headers:{Authorization:'Bearer '+token,
      'Content-Type':'application/json'},body:JSON.stringify({context:'teacher',section:'schedule',period:'upcoming'})});
    return (await response.json()).items.find((entry: any) => entry.title === 'Дроби и пропорции');
  });
  expect(lesson).toBeTruthy();
  await page.goto('/tg-app/?'+new URLSearchParams({context:'teacher',section:'schedule',item_id:String(lesson.id)}));
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('heading',{name:'Дроби и пропорции'})).toBeVisible();
  await expect(dialog.getByText('Начало:',{exact:true})).toBeVisible();
  await expect(dialog.getByText('Запланирован',{exact:true})).toBeVisible();
  await dialog.getByRole('button',{name:'Перенести'}).click();
  await expect(dialog.getByRole('heading',{name:'Перенос урока'})).toBeVisible();
});

test('student opens the assigned work from the notification inbox', async ({page}) => {
  await openRole(page,'student');
  await openNavigation(page,'Уведомления');
  await page.getByRole('button',{name:/Назначено домашнее задание/}).click();
  const response = page.waitForResponse(r => r.url().endsWith('/tg-app/api/workspace') &&
    r.request().postDataJSON()?.section === 'work_detail');
  await page.getByRole('button',{name:'Открыть связанный раздел'}).click();
  expect((await response).ok()).toBeTruthy();
  await expect(page.getByRole('dialog')).toBeVisible();
});

test('balance notifications open the recipient balance card', async ({page}) => {
  await openRole(page,'student');
  await openNavigation(page,'Уведомления');
  await page.getByRole('button',{name:/Баланс занятий обновлён/}).click();
  const detail = page.waitForResponse(r => r.url().endsWith('/workspace') &&
    r.request().postDataJSON()?.section === 'entity_detail' && r.request().postDataJSON()?.kind === 'finance');
  await page.getByRole('button',{name:'Открыть связанный раздел'}).click();
  expect((await detail).status()).toBe(200);
  await expect(page.getByRole('dialog',{name:'Баланс'})).toBeVisible();
  await expect(page.getByText('Учтено за 30 дней:',{exact:false})).toBeVisible();
});

test('parent opens the specific child balance from a deep link', async ({page}) => {
  await openRole(page,'parent','?context=parent&section=finance&child_id=201&item_id=201');
  await expect(page.getByRole('dialog',{name:'Баланс'})).toBeVisible();
  await expect(page.getByText('Учтено за 30 дней:',{exact:false})).toBeVisible();
});

test('student inspects recorded deductions, upcoming lessons and assigned plans', async ({page}) => {
  await openRole(page,'student');
  await page.goto('/tg-app/?context=student&section=finance');
  await page.getByRole('button',{name:/Илья Морозов/}).click();
  await expect(page.getByText('Учтено за 30 дней:')).toBeVisible();
  await page.getByRole('button',{name:'История списаний'}).click();
  await expect(page.getByText('Сортировка слиянием')).toBeVisible();
  await expect(page.getByText('Единиц:')).toBeVisible();
  await page.getByRole('button',{name:'К балансу'}).click();
  await page.getByRole('button',{name:'Предстоящие списания'}).click();
  await expect(page.getByText(/Списание произойдёт после подтверждения/)).toBeVisible();
  await page.getByRole('button',{name:'К балансу'}).click();
  await page.getByRole('button',{name:'Изменения баланса'}).click();
  await expect(page.getByText('Изменение: +3')).toBeVisible();
  await expect(page.getByText(/История может быть неполной/)).toBeVisible();
  await page.getByRole('button',{name:'К балансу'}).click();
  await page.getByRole('button',{name:'История тарифов'}).click();
  await expect(page.getByText('Индивидуальные занятия')).toBeVisible();
});

test('admin opens the exact support request from a digest link', async ({page}) => {
  await openRole(page,'admin');
  const item = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    const response = await fetch('/tg-app/api/workspace',{method:'POST',headers:{Authorization:'Bearer '+token,
      'Content-Type':'application/json'},body:JSON.stringify({context:'admin',section:'problems'})});
    return (await response.json()).items[0];
  });
  expect(item).toBeTruthy();
  await page.goto('/tg-app/?'+new URLSearchParams({context:'admin',section:'problems',item_id:String(item.id)}));
  await expect(page.getByRole('textbox',{name:'Причина изменения'})).toBeVisible();
});

test('admin handles support with confirmation', async ({page}) => {
  await openRole(page,'admin');
  await page.getByRole('button',{name:'Обращения',exact:true}).first().click();
  await page.getByRole('button',{name:/Обращение #/}).click();
  await page.getByRole('textbox',{name:'Причина изменения'}).fill('Проверяем обращение');
  await page.getByRole('dialog').getByRole('button',{name:'В работе'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Статус сохранён');
});

test('creator inspects metrics and configures a digest', async ({page}) => {
  await openRole(page,'creator');
  await page.getByRole('button',{name:'Профиль и настройки'}).click();
  await page.getByRole('menuitemradio',{name:'Преподаватель'}).click();
  await expect(page.locator('#side-role')).toHaveText('Преподаватель');
  await page.reload();
  await expect(page.locator('#side-role')).toHaveText('Преподаватель');
  await page.getByRole('button',{name:'Профиль и настройки'}).click();
  await page.getByRole('menuitemradio',{name:'Создатель'}).click();
  await expect(page.locator('#side-role')).toHaveText('Создатель');
  await page.getByRole('button',{name:'Показатели',exact:true}).first().click();
  await page.getByRole('button',{name:/Регистрации/}).last().click();
  await expect(page.getByText('По дням · UTC')).toBeVisible();
  await page.getByRole('button',{name:'Закрыть'}).click();
  await openNavigation(page,'Настройки');
  const weekly = page.getByText('Сводка за неделю',{exact:true});
  await expect(weekly).toBeVisible();
  const card = weekly.locator('..').locator('..');
  await card.getByRole('checkbox').check();
  await card.getByRole('button',{name:'Сохранить'}).click();
  await expect(page.getByRole('status')).toContainText('Расписание сохранено');
});

test('student configures quiet hours and platform timezone', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'student');
  await page.getByRole('button',{name:'Ещё',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'Настройки',exact:true}).click();
  await page.getByRole('checkbox',{name:'Тихие часы'}).check();
  await page.getByRole('spinbutton',{name:'Начало, час МСК'}).fill('23');
  await page.getByRole('spinbutton',{name:'Конец, час МСК'}).fill('7');
  await page.getByRole('button',{name:'Сохранить доставку'}).click();
  await expect(page.getByRole('status')).toContainText('Настройки доставки сохранены');
  const zone = page.getByRole('textbox',{name:'IANA, например Europe/Moscow'});
  await zone.fill('America/New_York');
  await page.getByRole('button',{name:'Изменить часовой пояс'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByText('Время: America/New_York')).toBeVisible();
  await zone.fill('Europe/Moscow');
  await page.getByRole('button',{name:'Изменить часовой пояс'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByText('Время: Europe/Moscow')).toBeVisible();
  const reminder = page.getByRole('checkbox',{name:'Урок за 60 минут'});
  await reminder.check();
  await expect(page.getByRole('status')).toContainText('Настройка сохранена');
  const informational = page.getByRole('checkbox',{name:'Информационные',exact:true});
  await informational.uncheck();
  await expect(page.getByRole('status')).toContainText('Приоритет сохранён');
  await informational.check();
  await expect(page.getByRole('status')).toContainText('Приоритет сохранён');
});

test('student creates and edits a personal task in the profile timezone', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'student');
  await page.getByRole('button',{name:'Ещё',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'Личные задачи'}).click();
  await page.getByRole('button',{name:'Создать'}).click();
  await page.getByLabel('Название').fill('Подготовить материалы');
  await page.getByLabel('Описание').fill('К занятию');
  await page.getByLabel('Дата',{exact:true}).fill('2026-12-19');
  await page.getByLabel('Срок · Europe/Moscow').fill('2026-12-19');
  await page.getByLabel('Время срока').fill('18:00');
  await page.getByRole('button',{name:'Создать задачу'}).click();
  await expect(page.getByRole('status')).toContainText('Задача создана');
  await page.getByRole('button',{name:/Подготовить материалы/}).click();
  await expect(page.getByText('Срок',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Изменить',exact:true}).click();
  await expect(page.getByLabel('Время срока')).toHaveValue('18:00');
  await page.getByLabel('Время срока').fill('19:30');
  await page.getByRole('button',{name:'Сохранить',exact:true}).click();
  await expect(page.getByRole('status')).toContainText('Задача обновлена');
  const task = await page.evaluate(async () => {
    const token = JSON.parse(sessionStorage.getItem('boo_tg_session')!).token;
    const response = await fetch('/tg-app/api/workspace',{method:'POST',
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
      body:JSON.stringify({context:'student',section:'tasks'})});
    return (await response.json()).items.find((item: any) => item.title === 'Подготовить материалы');
  });
  expect(task.deadline).toBe('2026-12-19T16:30:00Z');
  await page.goto('/tg-app/?context=student&section=tasks&task_id=' + task.id);
  await expect(page.getByRole('dialog').getByText('К занятию')).toBeVisible();
  await expect(page.getByRole('button',{name:'Изменить',exact:true})).toBeVisible();
});

test('student changes an entire notification category and an individual event', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openRole(page,'student');
  await page.getByRole('button',{name:'Ещё',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'Настройки',exact:true}).click();
  const category = page.getByText('📅 Занятия и расписание',{exact:true}).locator('..');
  await expect(category).toBeVisible();
  await category.getByRole('button',{name:'Выключить'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(category.getByText(/Включено 0 из/)).toBeVisible();
  const event = page.getByText('Назначение урока',{exact:true}).locator('..').getByRole('checkbox');
  await expect(event).not.toBeChecked();
  await event.check();
  await expect(category.getByText(/Включено 1 из/)).toBeVisible();
  await category.getByRole('button',{name:'Включить'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(event).toBeChecked();
});

test('teacher recovers from a lost read and a committed cancellation response', async ({page}) => {
  await openRole(page,'teacher');
  let lostRead = false;
  await page.route('**/tg-app/api/workspace', async route => {
    if (!lostRead && route.request().postDataJSON()?.section === 'schedule') {
      lostRead = true; await route.abort('failed');
    } else await route.continue();
  });
  await page.getByRole('button',{name:'Расписание',exact:true}).first().click();
  await expect(page.getByText('Нет связи. Проверьте подключение.')).toBeVisible();
  await page.getByRole('button',{name:'Повторить'}).click();
  await page.getByRole('button',{name:/Дроби и пропорции/}).click();
  await page.getByRole('button',{name:'Отменить урок'}).click();

  let firstKey = '', firstResult: any;
  await page.route('**/tg-app/api/workspace/command', async route => {
    if (!firstKey) {
      firstKey = route.request().postDataJSON().data.idempotency_key;
      firstResult = await (await route.fetch()).json();
      await route.abort('failed');
    } else await route.continue();
  });
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await expect(page.getByRole('status')).toContainText('Нет связи');
  expect(firstResult.replay).toBe(false);
  const replay = page.waitForResponse(r => r.url().endsWith('/tg-app/api/workspace/command'));
  await page.getByRole('button',{name:'Подтвердить'}).click();
  const response = await replay;
  expect(response.request().postDataJSON().data.idempotency_key).toBe(firstKey);
  expect((await response.json()).replay).toBe(true);
  await expect(page.getByRole('status')).toContainText('Урок отменён');
});

test('student retries timed out and malformed workspace responses', async ({page}) => {
  await openRole(page,'student');
  await page.clock.install();
  let held: Route | undefined, signal!: () => void, attempts = 0;
  const intercepted = new Promise<void>(resolve => { signal = resolve; });
  await page.route('**/tg-app/api/workspace', async route => {
    if (route.request().postDataJSON()?.section !== 'schedule') return route.continue();
    attempts++;
    if (attempts === 1) { held = route; signal(); return; }
    if (attempts === 2) return route.fulfill({status:200,contentType:'text/html',body:'Unavailable'});
    return route.continue();
  });
  await page.getByRole('button',{name:'Расписание',exact:true}).first().click();
  await intercepted;
  await page.clock.fastForward(15001);
  await expect(page.getByText('Нет связи. Проверьте подключение.')).toBeVisible();
  await held?.abort().catch(() => {});
  await page.getByRole('button',{name:'Повторить'}).click();
  await expect(page.getByText('Нет связи. Проверьте подключение.')).toBeVisible();
  await page.getByRole('button',{name:'Повторить'}).click();
  await expect(page.getByRole('button',{name:/Поиск в отсортированном массиве/})).toBeVisible();
});
