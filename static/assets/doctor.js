(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const dialog=$('doctorDialog'), run=$('doctorRun'), status=$('doctorProgress'), results=$('doctorResults');
  const labels={working:'Работает',setup:'Требует настройки',error:'Ошибка',unverified:'Не проверено'};
  const show=()=>{
    for(const id of ['settingsDialog','setupDialog'])$(id)?.close();
    if(!dialog.open)dialog.showModal();
  };
  $('doctorOpen').onclick=show;
  $('connectionDetails').onclick=show;
  window.localmindDoctor={open:show};
  function repair(tab) {
    dialog.close();
    $('settingsOpen').click();
    $('tab-'+tab).click();
  }
  function render(row) {
    const card=document.createElement('article');card.className='doctor-result';
    const title=document.createElement('h3');title.textContent=row.label;
    const message=document.createElement('p');message.textContent=(labels[row.status]||'Не проверено')+' · '+row.message;
    const details=document.createElement('details');
    const summary=document.createElement('summary');summary.textContent='Как исправить или проверить';
    const help=document.createElement('p');help.textContent=row.help;
    details.append(summary,help);
    const voice=/голос|озвуч|реч|микрофон|записи/i.test(row.label);
    if(voice||row.label==='Модель ассистента'||row.label==='Локальный AI'){
      const go=document.createElement('button');go.type='button';go.className='secondary';
      go.textContent=voice?'Открыть настройки голоса':'Настроить модель';
      go.onclick=()=>repair(voice?'voice':'model');
      details.append(go);
    }
    if(Number.isFinite(row.elapsed_ms)){
      const elapsed=document.createElement('p');elapsed.className='mini expert-only';
      elapsed.textContent='Время проверки: '+row.elapsed_ms+' мс';details.append(elapsed);
    }
    card.append(title,message);
    if(row.status!=='working'){details.open=row.status==='error';card.append(details);}
    return card;
  }
  run.onclick=async()=>{
    run.disabled=true;$('doctorSelfTest').disabled=true;
    results.replaceChildren();
    status.textContent='Выполняется проверка…';
    try{
      const response=await fetch('/api/doctor',{method:'POST',headers:{'Content-Type':'application/json','X-LocalMind-Key':$('key').value},
        body:JSON.stringify({run_tests:$('doctorSelfTest').checked})});
      if(!response.ok)throw Error(response.status===409?'Проверка уже выполняется. Попробуй позже.':'Проверка недоступна. Открой LocalMind заново и повтори.');
      const payload=await response.json();
      const issues=payload.checks.filter(row=>row.status!=='working');
      const working=payload.checks.filter(row=>row.status==='working');
      results.replaceChildren(...issues.map(render));
      if(working.length){
        const passed=document.createElement('details'), summary=document.createElement('summary');
        summary.textContent='Работает: '+working.length;
        passed.append(summary,...working.map(render));results.append(passed);
      }
      status.textContent='Проверка завершена.';
    }catch(error){status.textContent=error.message;}
    finally{run.disabled=false;$('doctorSelfTest').disabled=false;}
  };
})();
