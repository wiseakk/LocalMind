/* User mode: four destinations, concise settings, and one attachment entry. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  document.documentElement.dataset.expert='false';
  window.localmindScene?.setVisible(false);
  const advanced=$('settings-advanced');
  for(const id of ['modelTelemetry','diagnostics','diagnosticResult','technical','key','modelBenchmark','resetConversation']){
    const item=$(id);if(!item)continue;
    if(id==='key'){
      const label=document.querySelector('label[for="key"]');if(label){label.classList.add('expert-only');advanced.append(label);}
    }
    advanced.append(item);item.classList.add('expert-only');
  }
  for(const id of ['temperature','reasoning','contextTokens','responseTokens','keepAlive']){
    const label=$(id)?.closest('label');if(label){advanced.append(label);label.classList.add('expert-only');}
  }
  $('expertMode')?.addEventListener('change',event=>{document.documentElement.dataset.expert=String(event.target.checked);});
  // One set of model controls: both navigation entries open the same settings
  // section. Moving its children into another dialog left this tab empty in RC2.
  const show=event=>{
    if(!$('settingsDialog').open)$('settingsOpen').click();
    window.localmindSettingsOpener=event?.currentTarget||$('modelsOpen');
    $('homeModelOpen').click();window.localmindModels?.refresh();window.closeSidebar?.();
  };
  $('modelsOpen').addEventListener('click',show);
  $('model').addEventListener('click',show);
  $('settingsDialog').dataset.compact='true';
  $('settingsRoutes').hidden=true;
  const length=$('responseLength'), speak=$('speak');
  const lengthLabel=length.closest('label'), speakLabel=speak.closest('label');
  $('homeResponseSlot').append(length);$('homeSpeakSlot').append(speak);
  lengthLabel.remove();speakLabel.remove();
  $('settingsOpen').addEventListener('click',()=>window.localmindSettingsHome?.());
  for(const [id,tab] of [['homeModelOpen','model'],['homeVoiceOpen','voice'],['homeAdvanced','advanced']]){
    $(id).onclick=()=>$('tab-'+tab).click();
  }
  const micChoice=$('microphoneDevice');
  const showMic=()=>{$('homeMicrophone').textContent=micChoice.selectedOptions[0]?.textContent||'Системный по умолчанию';};
  micChoice.addEventListener('change',showMic);
  new MutationObserver(showMic).observe(micChoice,{childList:true});
  showMic();
  let inventory=null,hardware=null,info={},audio=null,objectURL=null,voiceRequest=null,voiceGeneration=null,micStream=null,micContext=null,micTimer=null,micFrame=0,micEpoch=0;
  const card=$('simpleModelCard');
  if(card){
    for(const node of [$('voiceProfile')?.closest('label'),$('sttProfileDescription'),$('sttProfileMeasurement')]){
      if(node){node.classList.add('expert-only');advanced.append(node);}
    }
  }
  const activeModel=()=>inventory?.models?.find(row=>row.name===inventory.active);
  const compact=row=>row.details?.family
    ? row.details.family.replace(/^gemma(\d)/i,'Gemma $1')+(row.details.parameter_size?' · '+row.details.parameter_size:'')
    : row.name;
  function parameters(row){
    const match=/^([0-9.]+)\s*([KMBT])?$/i.exec(row.details?.parameter_size||'');
    return match?Number(match[1])*({K:1e3,M:1e6,B:1e9,T:1e12}[match[2]?.toUpperCase()]||1):0;
  }
  function recommendation(){
    const rows=(inventory?.models||[]).filter(row=>row.selectable!==false&&row.size>0);
    const present=activeModel();
    const choice=$('modelPreference').value;
    if(choice==='auto')return rows.find(row=>row===present)||rows.find(row=>row.loaded)||[...rows].sort((a,b)=>a.size-b.size)[0];
    const budget=hardware?.ram_available;
    if(choice==='fast')return [...rows].sort((a,b)=>a.size-b.size)[0];
    if(choice==='smart'){
      const eligible=rows.filter(row=>row===present||budget>row.size*1.35);
      return [...eligible].sort((a,b)=>parameters(b)-parameters(a))[0];
    }
  }
  function modelCard(){
    if(!card)return;
    const current=activeModel(),candidate=recommendation(),choice=$('modelPreference').value;
    $('manualModelControls').hidden=choice!=='manual';
    $('settingsFindModel').hidden=Boolean(current);
    $('simpleModelName').textContent=current?compact(current):inventory?.error?'Локальный AI недоступен':'Модель ещё не выбрана';
    $('homeModel').textContent=$('simpleModelName').textContent;
    $('simpleModelVision').textContent=current?(current.capabilities?.includes('vision')?'Понимает изображения и снимки экрана.':'Принимает текст. Для снимков нужна модель, которая понимает изображения.'):'';
    const placements={GPU:'Используется видеокарта',CPU:'Используется процессор',hybrid:'Используются видеокарта и процессор',unloaded:'Модель загрузится при запросе',unknown:'Вычислительное устройство ещё не проверено'};
    $('simpleModelResources').textContent=current?placements[current.placement]||placements.unknown:
      'Выбери установленную модель или подготовь её с подтверждением загрузки.';
    const tips={auto:'Сохраняет текущий рабочий выбор, если он доступен.',fast:'Предлагает наименьшую установленную модель. Скорость зависит от компьютера.',smart:'Предлагает более крупную модель, если доступной памяти достаточно по предварительной оценке. Качество не измерено.',manual:'Выбирай точную установленную модель.'};
    $('modelRecommendation').textContent=tips[choice]+(candidate?' Сначала проверим '+compact(candidate)+'.':'');
    $('applyModelPreference').hidden=choice==='manual';
    $('applyModelPreference').disabled=!candidate;
  }
  if(card){
    window.addEventListener('localmind-model-inventory',event=>{inventory=event.detail;modelCard();});
    window.addEventListener('localmind-hardware',event=>{hardware=event.detail;modelCard();});
    $('modelPreference').addEventListener('change',modelCard);
    $('applyModelPreference').addEventListener('click',async event=>{
      const candidate=recommendation();if(!candidate)return;
      event.target.disabled=true;$('simpleModelResources').textContent='Загружаем модель и проверяем коротким ответом…';
      try{await window.localmindModels.api('/select',{model:candidate.name});await window.localmindModels.refresh();}
      catch(e){modelCard();$('simpleModelResources').textContent='Модель не прошла проверку. Прежний выбор сохранён. '+e.message;}
      finally{event.target.disabled=!recommendation();}
    });
    $('settingsFindModel').addEventListener('click',()=>{ $('settingsDialog').close();window.localmindSetup?.open('ai'); });
  }
  function openAccess(kind, target){
    $('settingsDialog').close();
    if(kind==='apps'||kind==='files'){window.localmindPermissionSection?.(kind,target);return;}
    if(kind==='projects'){$('workspacesOpen').click();return;}
    if(kind==='devices'){$('devicesOpen').click();return;}
    $('settingsOpen').click();$('tab-capabilities').click();$('screenAccess')?.focus();
  }
  window.localmindOpenPermission=openAccess;
  const screen=$('screenAccess'), screenStatus=$('screenAccessStatus');
  screen.onchange=async()=>{
    const wanted=screen.checked;
    screen.disabled=true;
    try{
      const response=await fetch('/api/setup/preferences',{method:'POST',
        headers:{...window.localmindSession.headers(),'Content-Type':'application/json'},
        body:JSON.stringify({screen_enabled:wanted})});
      if(!response.ok)throw Error();
      if(!wanted){
        const frame=window.localmindAttachments?.currentFrame();
        if(frame)window.localmindAttachments.removeFrame(frame.serverId);
      }
      screenStatus.textContent=wanted?'Область экрана выбираешь ты.':'Анализ экрана отключён.';
      await refresh();
    }catch{screen.checked=!wanted;screenStatus.textContent='Доступ не сохранён. Повтори попытку.';}
    finally{screen.disabled=false;}
  };
  $('homeApps').onclick=()=>openAccess('apps');
  $('homeScreen').onclick=()=>$('tab-capabilities').click();
  $('homeDevices').onclick=()=>openAccess('devices');
  $('homeFiles').onclick=()=>{$('settingsDialog').close();$('libraryOpen').click();};
  $('libraryOpen')?.addEventListener('click',()=>{$('libraryDialog').showModal();window.closeSidebar?.();});
  for(const [id,kind] of [['libraryFiles','files'],['libraryProjects','projects']]){
    $(id)?.addEventListener('click',()=>{$('libraryDialog').close();openAccess(kind);});
  }
  $('appearanceOpen')?.addEventListener('click',()=>$('tab-appearance').click());
  $('settingsHelp')?.addEventListener('click',()=>{$('settingsDialog').close();$('helpOpen').click();});
  window.addEventListener('localmind-product-info',e=>{
    info=e.detail;
    if(!screen.disabled)screen.checked=info.screen_enabled!==false;
    const recognition=$('simpleRecognitionStatus');
    if(recognition)recognition.textContent=info.voice?.profiles?.some(row=>row.ready)?'Распознавание подготовлено. Проверь короткую запись перед началом.':'Распознавание ещё не готово. Подготовь голос или используй текст.';
    const voices=info.voice?.voices||[];
    for (const option of $('ttsVoice')?.options||[]){
      const voice=voices.find(item=>item.id===option.value);
      if(voice)option.disabled=!voice.ready&&option.value!==$('ttsVoice').value;
    }
  });
  if($('simpleAccessCards')){
    for(const id of ['openAccessSettings','manageCapabilities','devices','demoNote','sourceSettings','composeActions']){
      const node=$(id)?.closest(id==='composeActions'?'label':'[id]');
      if(node){node.classList.add('expert-only');advanced.append(node);}
    }
  }
  $('recommendRecognition')?.addEventListener('click',()=>{
    const speech=info.voice?.profiles||[];
    const selected=speech.find(row=>row.id==='cpu-fast'&&row.ready)
      || speech.find(row=>row.id==='gpu-quality'&&row.ready);
    if(!selected){$('simpleRecognitionStatus').textContent='Подготовь распознавание. Рекомендуется лёгкая модель речи.';return;}
    $('voiceProfile').value=selected.id;$('voiceProfile').dispatchEvent(new Event('change'));
    $('simpleRecognitionStatus').textContent='Рекомендуемый режим сохранён. Можно проверить запись.';
  });
  $('expertSearch')?.addEventListener('input',e=>{
    const value=e.target.value.trim().toLowerCase();
    const matches=[...advanced.querySelectorAll('label.expert-only,button.expert-only')];
    if(value&&!$('expertMode').checked){
      $('expertMode').checked=true;$('expertMode').dispatchEvent(new Event('change'));
    }
    for(const node of matches)node.hidden=Boolean(value&&!node.textContent.toLowerCase().includes(value));
    $('expertSearchStatus').textContent=value?'Найдено: '+matches.filter(node=>!node.hidden).length:'';
  });
  function stopMic(){
    micEpoch++;
    clearTimeout(micTimer);cancelAnimationFrame(micFrame);micStream?.getTracks().forEach(track=>track.stop());
    micContext?.close().catch(()=>{});micStream=micContext=null;
    if($('microphoneLevel')){$('microphoneLevel').value=0;$('microphoneLevel').hidden=true;}
    if($('testMicrophone'))$('testMicrophone').textContent='Проверить микрофон';
  }
  function stopPreview(){
    voiceRequest?.abort();voiceRequest=null;audio?.pause();audio=null;
    const generation=voiceGeneration;voiceGeneration=null;
    if(generation)fetch('/api/tts/cancel',{method:'POST',headers:{...window.localmindSession.headers(),'Content-Type':'application/json'},
      body:JSON.stringify({generation_id:generation}),keepalive:true}).catch(()=>{});
    if(objectURL)URL.revokeObjectURL(objectURL);objectURL=null;
    $('previewVoice').textContent='Прослушать';
  }
  $('testMicrophone')?.addEventListener('click',async()=>{
    const message=$('microphoneTestStatus'),button=$('testMicrophone');
    if(micStream||button.textContent==='Отменить проверку'){stopMic();message.textContent='Проверка завершена.';return;}
    const epoch=++micEpoch;
    button.textContent='Отменить проверку';message.textContent='Разреши доступ, затем скажи несколько слов.';
    try{
      if(!navigator.mediaDevices?.getUserMedia)throw Error('Микрофон недоступен в этом окне.');
      const device=$('microphoneDevice').value;
      const stream=await navigator.mediaDevices.getUserMedia({audio:device?{deviceId:{exact:device}}:true});
      if(epoch!==micEpoch){stream.getTracks().forEach(track=>track.stop());return;}
      micStream=stream;micContext=new AudioContext();await micContext.resume();
      if(epoch!==micEpoch)return;
      const analyser=micContext.createAnalyser();micContext.createMediaStreamSource(micStream).connect(analyser);
      const samples=new Float32Array(analyser.fftSize),meter=$('microphoneLevel');let heard=false;meter.hidden=false;
      function tick(){
        analyser.getFloatTimeDomainData(samples);
        const rms=Math.sqrt(samples.reduce((sum,value)=>sum+value*value,0)/samples.length);
        heard ||= rms>0.015;meter.value=Math.min(1,rms*5);
        if(heard)message.textContent='Входной сигнал есть. Аудио не сохраняется.';
        micFrame=requestAnimationFrame(tick);
      }
      tick();micTimer=setTimeout(()=>{stopMic();message.textContent=heard?'Входной сигнал подтверждён.':'Сигнал не обнаружен. Выбери другой вход и повтори.';},10000);
      $('refreshMicrophones').click();
    }catch(e){if(epoch===micEpoch){stopMic();message.textContent=e.name==='NotAllowedError'?'Доступ отклонён. Разреши микрофон при следующем запросе.':'Не удалось открыть выбранный микрофон. Проверь подключение.';}}
  });
  $('previewVoice')?.addEventListener('click',async()=>{
    if(audio||voiceRequest){stopPreview();$('voicePreviewStatus').textContent='Прослушивание остановлено.';return;}
    const output=$('voicePreviewStatus'),controller=new AbortController();voiceRequest=controller;
    voiceGeneration=crypto.randomUUID().replaceAll('-','');
    $('previewVoice').textContent='Остановить';
    output.textContent='Готовим пробную фразу…';
    try{
      const r=await fetch('/api/tts',{method:'POST',headers:{...window.localmindSession.headers(),'Content-Type':'application/json'},
        body:JSON.stringify({text:'Здравствуйте. Вот как звучит мой голос.',voice:$('ttsVoice').value,generation_id:voiceGeneration}),signal:controller.signal});
      if(!r.ok)throw Error((await r.json()).detail);
      const blob=await r.blob();if(controller.signal.aborted)return;
      voiceGeneration=null;
      objectURL=URL.createObjectURL(blob);audio=new Audio(objectURL);
      audio.volume=Number($('voiceVolume').value)/100;audio.playbackRate=Number($('voiceRate').value);
      audio.onended=()=>{stopPreview();output.textContent='Пробная фраза завершилась.';};
      await audio.play();
      if(!controller.signal.aborted)output.textContent='Воспроизводится пробная фраза.';
    }catch(e){if(!controller.signal.aborted){stopPreview();output.textContent=e.message||'Озвучка недоступна. Подготовь голос в настройках.';}}
  });
  $('settingsDialog').addEventListener('close',()=>{stopMic();stopPreview();});
  window.addEventListener('pagehide',()=>{stopMic();stopPreview();});
  // Hidden legacy controls keep existing module references stable, never tab stops.
  for(const id of ['imageAttach','voiceMode','graphToggle','skyPanel'])if($(id))$(id).hidden=true;
  document.querySelector('.voice-divider')?.remove();
  document.querySelector('.prototype-note')?.remove();
  // All pausing/queue state changes originate in speech.js.
  window.addEventListener('localmind-playback',event=>{
    for(const id of ['pauseAudio','stopAudio'])if($(id))$(id).hidden=!event.detail.active;
  });
})();
