import fs from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';

const root=process.env.LOCALMIND_QUALITY_OUTPUT;
const baseline=process.platform==='linux' &&
  existsSync(new URL('./visual-baseline/approved.json',import.meta.url));
const instance='f'.repeat(32);

async function fixture(page) {
  await page.route('**/api/**',route=>{
    const routePath=new URL(route.request().url()).pathname;
    const common={server_instance:instance,demo:true,devices:[],voice:{voices:[]},jobs:[],
                  models:[],apps:[],conversations:[],sources:[],folder:{allowed:false}};
    if(routePath==='/api/setup')return route.fulfill({json:{
      onboarding:{completed:true},tour:{completed:true},preferences:{},
      voice:[],ollama:{state:'unavailable',active_installed:false},
    }});
    return route.fulfill({json:common});
  });
  await page.goto('/');
  await expect(page.locator('#status')).toContainText('Готов к работе');
  await page.evaluate(()=>document.fonts.ready);
}

async function openRail(page,id) {
  if(await page.locator('#sidebarToggle').isVisible())await page.locator('#sidebarToggle').click();
  await page.locator('#'+id).click();
}

async function screenshot(page,testInfo,name) {
  const target=root?path.join(root,'screenshots',name):testInfo.outputPath(name);
  await fs.mkdir(path.dirname(target),{recursive:true});
  await page.screenshot({path:target,animations:'disabled',caret:'hide',scale:'css'});
  if(baseline)await expect(page).toHaveScreenshot(name,{maxDiffPixelRatio:0.005,scale:'css'});
}

async function dialogFits(dialog,page) {
  const bounds=await dialog.boundingBox();
  const viewport=page.viewportSize();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x+bounds.width).toBeLessThanOrEqual(viewport.width+1);
  expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  const clipped=await dialog.locator('h2, label, button').evaluateAll(nodes=>nodes
    .filter(node=>node.getClientRects().length && node.clientWidth>0 &&
      ['hidden','clip'].includes(getComputedStyle(node).overflowX) && node.scrollWidth>node.clientWidth+2)
    .map(node=>node.id||node.textContent.trim()));
  expect(clipped).toEqual([]);
}

test('mouse wheel brings the last settings button into reach after resize',async({page})=>{
  await fixture(page);
  await page.setViewportSize({width:430,height:490});
  await openRail(page,'settingsOpen');
  const dialog=page.locator('#settingsDialog');
  const bottom=page.locator('#homeAdvanced');
  await dialogFits(dialog,page);
  await expect(bottom).not.toBeInViewport();
  const box=await dialog.boundingBox();
  await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
  const position=()=>dialog.evaluate(el=>el.scrollTop);
  const start=await position();
  await page.mouse.wheel(0,320);
  await expect.poll(position).toBeGreaterThan(start);
  await page.mouse.wheel(0,2500);
  await expect(bottom).toBeInViewport({ratio:1});
  await bottom.click();
  await expect(page.locator('#settings-advanced')).toBeVisible();
  await page.locator('#settingsBack').click();
  await expect(page.locator('#homeModelOpen')).toBeFocused();
  await page.setViewportSize({width:1280,height:800});
  await dialogFits(dialog,page);
  await page.keyboard.press('Escape');
  await expect(page.locator('#message')).toBeInViewport();
});

for(const viewport of [{name:'wide',width:1440,height:1000},{name:'compact',width:540,height:720}]){
  for(const theme of ['dark','light']){
    test(`visual navigation ${viewport.name} ${theme}`,async({page},testInfo)=>{
      await page.setViewportSize({width:viewport.width,height:viewport.height});
      await page.emulateMedia({reducedMotion:'reduce'});
      await page.addInitScript(choice=>localStorage.setItem('localmind.theme.v1',choice),theme);
      await fixture(page);
      await expect(page.locator('html')).toHaveAttribute('data-theme',theme);
      await expect(page.locator('#message')).toBeInViewport();
      await screenshot(page,testInfo,`wisea-${viewport.name}-${theme}-chat.png`);
      for(const [name,opener,id] of [
        ['library','libraryOpen','libraryDialog'],['devices','devicesOpen','devicesDialog'],
        ['settings','settingsOpen','settingsDialog'],
      ]){
        await openRail(page,opener);
        const dialog=page.locator('#'+id);
        await expect(dialog).toBeVisible();
        await dialogFits(dialog,page);
        await screenshot(page,testInfo,`wisea-${viewport.name}-${theme}-${name}.png`);
        await page.keyboard.press('Escape');
        await expect(dialog).not.toBeVisible();
      }
    });
  }
}

test('backend connection recovers in place and preserves the message draft',async({page})=>{
  let available=false;
  await page.route('**/api/info',route=>available?
    route.fulfill({json:{server_instance:instance,demo:true,devices:[],voice:{}}}):route.abort());
  await page.goto('/');
  await expect(page.locator('#connectionWarning')).toBeVisible();
  await page.locator('#message').fill('Незавершённое сообщение');
  available=true;
  await openRail(page,'settingsOpen');
  await expect(page.locator('#connectionWarning')).toBeHidden();
  await page.keyboard.press('Escape');
  await expect(page.locator('#message')).toHaveValue('Незавершённое сообщение');
});
