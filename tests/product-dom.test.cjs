/* Product navigation checks, distinct from real browser layout/voice gates. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'http://127.0.0.1:8765',runScripts:'outside-only',pretendToBeVisual:true});
const w=dom.window,d=w.document;
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
w.fetch=async url=>Response.json(url==='/api/setup'?{onboarding:{completed:false},tour:{completed:false,skipped:false},voice:[
  {kind:'asr',profile:'cpu-fast',model:'small',required:false,state:'model_missing'},
  {kind:'asr',profile:'balanced',model:'small',required:true,state:'model_missing'},
  {kind:'asr',profile:'gpu-quality',model:'medium',required:false,state:'model_missing'},
  {kind:'tts',state:'model_missing'}],ollama:{state:'ready',active_installed:true}}:url==='/api/home'?{configured:false}:url==='/api/permissions/personal'?{enabled:false,roots:[],server_instance:'test'}:{jobs:[]});
w.localmindModels={refresh:()=>{}};
w.closeSidebar=()=>{};
d.querySelector('#settingsOpen').onclick=()=>d.querySelector('#settingsDialog').showModal();
for(const file of ['interface.js','home.js','access.js','product.js','downloads.js','setup.js'])w.eval(fs.readFileSync('static/assets/'+file,'utf8'));
(async()=>{
  try{
    await new Promise(r=>setTimeout(r,5));
    assert.equal(d.querySelector('#setupDialog').open,true);
    for(let i=0;i<3;i++)d.querySelector('#setupNext').click();
    assert.equal(d.querySelectorAll('#setupDialog .model-card').length,2,'separate recognition and voice resources');
    assert.equal([...d.querySelectorAll('#setupDialog .model-card button')].filter(b=>b.textContent==='Подготовить распознавание').length,1);
    assert.deepEqual([...d.querySelectorAll('.rail-nav>button')].map(b=>b.id),['chatNav','libraryOpen','devicesOpen','settingsOpen']);
    assert.ok(!d.querySelector('.rail-nav #historyOpen'));
    assert.equal(d.querySelector('#skyPanel').hidden,true);
    assert.equal(d.querySelector('#imageAttach').hidden,true);
    assert.equal(d.querySelector('#pauseAudio').hidden,true);
    assert.ok(d.querySelector('#settings-advanced #manageCapabilities'));
    assert.deepEqual([...d.querySelectorAll('#settingsHome section:nth-child(3) button')].map(b=>b.id),
      ['homeApps','homeFiles','homeScreen','homeDevices']);
    d.querySelector('#setupDialog').close();
    d.querySelector('#modelsOpen').click();
    assert.equal(d.querySelector('#settingsDialog').open,true);
    assert.ok(d.querySelector('#settings-model #modelSelect'));
    assert.equal(d.querySelector('#settings-model').hidden,false);
    d.querySelector('#downloadsOpen').click();
    assert.equal(d.querySelector('#downloadsDialog').open,true);
    d.querySelector('#downloadsDialog').close();
    const tabs=[...d.querySelectorAll('[data-settings]')];
    assert.deepEqual(tabs.map(b=>b.textContent),['Ассистент','Голос','Доступ к компьютеру','Дополнительно','Оформление']);
    assert.ok(d.querySelector('#settingsHome #doctorOpen'));
    assert.equal(d.querySelector('#settingsRoutes').hidden,true);
    assert.equal(d.querySelector('#tab-appearance').hidden,true);
    d.querySelector('#settingsBack').click();
    assert.equal(d.querySelector('#settingsHome').hidden,false);
    assert.equal(d.activeElement.id,'homeModelOpen');
    d.querySelector('#homeScreen').click();
    assert.equal(d.querySelector('#settings-capabilities').hidden,false);
    d.querySelector('#settingsBack').click();
    d.querySelector('#homeAdvanced').click();
    assert.equal(d.querySelector('#settings-advanced').hidden,false);
    w.dispatchEvent(new w.CustomEvent('localmind-playback',{detail:{active:true}}));
    assert.equal(d.querySelector('#pauseAudio').hidden,false);
    w.dispatchEvent(new w.CustomEvent('localmind-playback',{detail:{active:false}}));
    assert.equal(d.querySelector('#stopAudio').hidden,true);
    assert.ok(d.querySelector('#settings-advanced #key'));
    assert.equal(d.querySelector('[name="accessMode"]:checked').value,'restricted');
    assert.ok(d.querySelector('#accessDialog'));
    assert.ok(d.querySelector('#capabilitiesOpen'));
    assert.ok(d.querySelector('#connectionWarning #connectionDetails'));
    console.log('PASS product navigation, settings keyboard order, setup repair, downloads and active playback controls');
  }finally{w.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
