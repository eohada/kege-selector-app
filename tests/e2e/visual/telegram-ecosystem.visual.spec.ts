import fs from 'node:fs';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { runGeometryAudit } from './geometry-audit';

const sections: Record<string, string[]> = {
  teacher: ['schedule','students','homework','review','materials','finance','tasks','family_comments','notifications','delivery_history','settings'],
  student: ['schedule','homework','progress','materials','finance','tasks','notifications','delivery_history','settings'],
  parent: ['children','schedule','homework','progress','finance','family_comments','notifications','delivery_history','settings'],
  admin: ['users','problems','moderation','activity','metrics','notifications','delivery_history','settings'],
  creator: ['metrics','users','problems','moderation','activity','notifications','delivery_history','settings'],
};

async function syntheticApp(page: Page, initial = 'teacher', dark = false) {
  let context = initial;
  const tasks: any[] = [];
  await page.addInitScript(({ dark }) => {
    const callbacks: Record<string, () => void> = {};
    (window as any).Telegram = {WebApp: {
      initData:'hash=synthetic', colorScheme:dark ? 'dark' : 'light', ready(){}, expand(){},
      setHeaderColor(){}, setBackgroundColor(){}, onEvent(){}, HapticFeedback:{selectionChanged(){}},
      BackButton:{show(){},hide(){},onClick(fn: () => void){callbacks.back = fn;}},
    }};
  }, {dark});
  await page.route('http://telegram.test/**', async route => {
    const url = new URL(route.request().url()), pathname = url.pathname;
    if (pathname === '/tg-app/') {
      const html = fs.readFileSync('templates/telegram/ecosystem.html','utf8')
        .replace(/{{\s*url_for\('static', filename='([^']+)'\)\s*}}/g, '/static/$1');
      return route.fulfill({contentType:'text/html',body:html});
    }
    if (pathname === '/static/js/vendor/telegram-web-app.js') return route.fulfill({contentType:'text/javascript',body:''});
    if (pathname.startsWith('/static/')) {
      const file = path.join('static',pathname.slice('/static/'.length));
      return route.fulfill({contentType:file.endsWith('.css') ? 'text/css' : 'text/javascript',body:fs.readFileSync(file)});
    }
    const data = route.request().postDataJSON() || {};
    if (pathname.endsWith('/session')) return route.fulfill({json:{ok:true,token:'synthetic-session'}});
    if (pathname.endsWith('/context/switch')) { context = data.active_context; return route.fulfill({json:{ok:true}}); }
    if (pathname.endsWith('/workspace/command')) {
      if (data.action === 'task.create') tasks.push({id:tasks.length+1,title:data.data.title,subtitle:data.data.description,
        badge:'active',revision:1});
      return route.fulfill({json:{ok:true,id:tasks.length}});
    }
    if (pathname.endsWith('/workspace')) {
      const role = data.context || context;
      if (data.section === 'home') return route.fulfill({json:{ok:true,context:role,contexts:Object.keys(sections),
        sections:sections[role],name:'Александра',timezone:'Europe/Moscow',
        children:[{id:2,title:'Ребёнок',subtitle:'full'}],
        today:{lessons:[{id:10,topic:'Алгоритмы и структуры данных',teacher_name:'Анна Петрова',
          starts_at:'2026-12-19T13:00:00Z',duration:60}],urgent_assignments:[{id:20,title:'Динамическое программирование',
          deadline:'2026-12-20T13:00:00Z',is_overdue:true}],pending_review_count:2}}});
      if (data.section === 'tasks') return route.fulfill({json:{ok:true,items:tasks,page:1,has_more:false}});
      if (data.section === 'delivery_history') return route.fulfill({json:{ok:true,page:1,has_more:false,
        items:[{id:1,title:'Новое домашнее задание',subtitle:'Отправлено 19.12.2026 16:00 · попыток: 2',badge:'Отправлено'},
          {id:2,title:'Напоминание об уроке',subtitle:'Последняя попытка 19.12.2026 15:00 · попыток: 1',badge:'Повторная попытка'}]}});
      if (data.section === 'progress') return route.fulfill({json:{ok:true,items:[],page:1,has_more:false,
        summary:{weeks:[{average:60},{average:70},{average:null},{average:85}],
          topics:{covered:[{title:'Сортировка'}],mastered:[{title:'Сортировка',topic:'Алгоритмы',percent:90}],
            weak:[{title:'Поиск',topic:'Алгоритмы',percent:40}],
            recommendations:[{title:'Поиск',topic:'Алгоритмы',percent:40,reason:'weak'}]}}}});
      if (data.section === 'settings') return route.fulfill({json:{ok:true,sessions:[],
        delivery:{enabled:true,quiet_start:22,quiet_end:8},
        categories:[{category:'lessons',title:'📅 Занятия и расписание',enabled_count:1,count:2}],
        priorities:{urgent:true,normal:true,informational:true,analytics:true,motivational:true},
        preferences:[{kind:'lesson_reminder_30',title:'Урок за 30 минут',category:'lessons',enabled:true,editable:true},
          {kind:'lesson_reminder_60',title:'Урок за 60 минут',category:'lessons',enabled:false,editable:true}],
        digests:[{period:'morning',time:'08:00',weekday:0,enabled:false}]}});
      return route.fulfill({json:{ok:true,items:[{id:10,title:'Алгоритмы и структуры данных',subtitle:'Учебный курс',
        badge:'planned',starts_at:'2026-12-19T13:00:00Z'}],page:1,has_more:false}});
    }
    return route.fulfill({json:{ok:true}});
  });
  await page.goto('http://telegram.test/tg-app/');
  await expect(page.getByRole('heading',{name:'Здравствуйте, Александра!'})).toBeVisible();
}

test.use({ launchOptions: { executablePath: '/usr/bin/chromium' } });
test.describe('Telegram workspace synthetic WebView', () => {
  for (const viewport of [{width:1440,height:900},{width:1366,height:768},{width:1024,height:768},{width:390,height:844}]) {
    test(`delivery history ${viewport.width}`, async ({page}) => {
      await page.setViewportSize(viewport);
      await syntheticApp(page,'student');
      if (viewport.width >= 960) await page.locator('#side-nav').getByRole('button',{name:'Доставка Telegram'}).click();
      else {
        await page.getByRole('button',{name:'Ещё',exact:true}).click();
        await page.getByRole('dialog').getByRole('button',{name:'Доставка Telegram'}).click();
      }
      await expect(page.getByRole('heading',{name:'Доставка Telegram'})).toBeVisible();
      for (const detail of [false,true]) {
        if (detail) {
          await page.getByRole('button',{name:/Новое домашнее задание/}).click();
          await expect(page.getByRole('dialog')).toBeVisible();
        }
        const suffix = `${viewport.width}-delivery${detail ? '-detail' : ''}`;
        const report = await runGeometryAudit(page, '/tg-app/delivery');
        expect(report.findings.filter(f => f.severity === 'FAIL')).toEqual([]);
        if (process.env.TELEGRAM_VISUAL_REPORT) {
          fs.mkdirSync(process.env.TELEGRAM_VISUAL_REPORT,{recursive:true});
          fs.writeFileSync(path.join(process.env.TELEGRAM_VISUAL_REPORT,`${suffix}.json`),JSON.stringify(report,null,2));
        }
        fs.mkdirSync('artifacts/visual/telegram-v1',{recursive:true});
        await page.screenshot({path:`artifacts/visual/telegram-v1/${suffix}.png`,fullPage:true});
      }
    });
    test(`geometry ${viewport.width}`, async ({page}) => {
      await page.setViewportSize(viewport);
      await syntheticApp(page);
      const report = await runGeometryAudit(page, '/tg-app-v1');
      expect(report.findings.filter(f => f.severity === 'FAIL')).toEqual([]);
      if (process.env.TELEGRAM_VISUAL_REPORT) {
        fs.mkdirSync(process.env.TELEGRAM_VISUAL_REPORT,{recursive:true});
        fs.writeFileSync(path.join(process.env.TELEGRAM_VISUAL_REPORT,`${viewport.width}.json`),JSON.stringify(report,null,2));
      }
      fs.mkdirSync('artifacts/visual/telegram-v1',{recursive:true});
      await page.screenshot({path:`artifacts/visual/telegram-v1/${viewport.width}.png`});
    });
    test(`personal task form ${viewport.width}`, async ({page}) => {
      await page.setViewportSize(viewport);
      await syntheticApp(page,'student');
      if (viewport.width >= 960) await page.locator('#side-nav').getByRole('button',{name:'Личные задачи'}).click();
      else {
        await page.getByRole('button',{name:'Ещё',exact:true}).click();
        await page.getByRole('dialog').getByRole('button',{name:'Личные задачи'}).click();
      }
      await page.getByRole('button',{name:'Создать'}).click();
      await expect(page.getByLabel('Срок · Europe/Moscow')).toBeVisible();
      const report = await runGeometryAudit(page, '/tg-app/tasks/new');
      expect(report.findings.filter(f => f.severity === 'FAIL')).toEqual([]);
      if (process.env.TELEGRAM_VISUAL_REPORT) {
        fs.mkdirSync(process.env.TELEGRAM_VISUAL_REPORT,{recursive:true});
        fs.writeFileSync(path.join(process.env.TELEGRAM_VISUAL_REPORT,`${viewport.width}-task.json`),JSON.stringify(report,null,2));
      }
      fs.mkdirSync('artifacts/visual/telegram-v1',{recursive:true});
      await page.screenshot({path:`artifacts/visual/telegram-v1/${viewport.width}-task.png`});
    });
    test(`learning progress ${viewport.width}`, async ({page}) => {
      await page.setViewportSize(viewport);
      await syntheticApp(page,'student');
      if (viewport.width >= 960) await page.locator('#side-nav').getByRole('button',{name:'Прогресс'}).click();
      else await page.locator('#bottom-nav').getByRole('button',{name:'Прогресс'}).click();
      await expect(page.getByText('Что повторить',{exact:true})).toBeVisible();
      const report = await runGeometryAudit(page, '/tg-app/progress');
      expect(report.findings.filter(f => f.severity === 'FAIL')).toEqual([]);
      if (process.env.TELEGRAM_VISUAL_REPORT) {
        fs.mkdirSync(process.env.TELEGRAM_VISUAL_REPORT,{recursive:true});
        fs.writeFileSync(path.join(process.env.TELEGRAM_VISUAL_REPORT,`${viewport.width}-progress.json`),JSON.stringify(report,null,2));
      }
      fs.mkdirSync('artifacts/visual/telegram-v1',{recursive:true});
      await page.screenshot({path:`artifacts/visual/telegram-v1/${viewport.width}-progress.png`,fullPage:true});
    });
  }
  test('role switch, filters and task creation on mobile', async ({page}) => {
    await page.setViewportSize({width:390,height:844});
    await syntheticApp(page, 'teacher', true);
    await page.getByRole('button',{name:'Рабочая роль: Преподаватель'}).click();
    await page.getByRole('menuitemradio',{name:'Ученик'}).click();
    await expect(page.getByRole('button',{name:'Рабочая роль: Ученик'})).toBeVisible();
    await page.getByRole('button',{name:'Расписание',exact:true}).first().click();
    await page.getByRole('button',{name:'Сегодня',exact:true}).click();
    await expect(page.getByRole('button',{name:'Сегодня',exact:true})).toHaveAttribute('aria-pressed','true');
    await page.getByRole('button',{name:'Назад',exact:true}).first().click();
    await page.getByRole('button',{name:'Ещё',exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Личные задачи'}).click();
    await page.getByRole('button',{name:'Создать'}).click();
    await page.getByRole('textbox',{name:'Название'}).fill('Подготовить конспект');
    await page.getByRole('button',{name:'Создать задачу'}).click();
    await expect(page.getByRole('button',{name:/Подготовить конспект/})).toBeVisible();
  });
  test('delivery settings fit a mobile viewport', async ({page}) => {
    await page.setViewportSize({width:390,height:844});
    await syntheticApp(page,'student');
    await page.getByRole('button',{name:'Ещё'}).click();
    await page.getByRole('dialog').getByRole('button',{name:'Настройки'}).click();
    await expect(page.getByText('Частота напоминаний')).toBeVisible();
    await expect(page.getByText('📅 Занятия и расписание',{exact:true})).toBeVisible();
    await expect(page.getByRole('checkbox',{name:'Информационные'})).toBeVisible();
    const report = await runGeometryAudit(page, '/tg-app/settings');
    expect(report.findings).toEqual([]);
  });
});
