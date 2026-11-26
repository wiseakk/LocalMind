/* Explicit workspace grants and read-only source viewer. */
(() => {
  const get=id=>document.getElementById(id);
  const dialog=get('workspacesDialog');
  if(!dialog)return;
  const status=get('workspaceStatus'), list=get('workspaceList');
  let active=null, busy=false, ticket=0, timer=null, sourceTicket=0, shown=null;
  try{active=localStorage.getItem('localmind.workspace.active');}catch{}
  function select(id,name){
    active=id;
    try{if(id)localStorage.setItem('localmind.workspace.active',id);else localStorage.removeItem('localmind.workspace.active');}catch{}
    get('workspacesOpen').title=name?'Проект: '+name:'Рабочие пространства';
    window.dispatchEvent(new CustomEvent('localmind:workspace-changed',{detail:{id}}));
  }
  async function api(path,body){
    const options=body===undefined?{}:{method:'POST',body:JSON.stringify(body)};
    const result=await fetch('/api/workspaces'+path,{...options,headers:{...window.localmindSession.headers(),'Content-Type':'application/json'}});
    const data=await result.json();
    if(!result.ok)throw Error(data.detail||'Пространство недоступно.');
    return data;
  }
  function button(text,fn,disabled=false){
    const element=document.createElement('button');element.type='button';element.className='secondary';
    element.textContent=text;element.disabled=disabled;element.addEventListener('click',fn);return element;
  }
  async function refresh(){
    clearTimeout(timer);
    const stamp=++ticket;
    try{
      const data=await api('');
      if(stamp!==ticket)return;
      list.replaceChildren();
      const current=data.workspaces.find(row=>row.id===active&&row.granted);
      if(active&&!current)select(null);
      if(!data.workspaces.length)list.textContent='Пока нет подключённых папок.';
      for(const row of data.workspaces){
        const item=document.createElement('section');item.className='notice';
        const name=document.createElement('strong');name.textContent=row.name+(active===row.id?' · активное':'');
        const path=document.createElement('p');path.textContent=row.root;
        const summary=document.createElement('p');
        const states={idle:'Индекс ещё не создан',indexing:'Индексация',ready:'Индекс готов',cancelled:'Отменено',revoked:'Доступ отозван',error:'Ошибка'};
        summary.textContent=`${states[row.status]||row.status} · файлов ${row.count}`;
        if(row.updated)summary.textContent+=' · '+new Date(row.updated*1000).toLocaleString('ru-RU');
        if(row.scanned)summary.textContent+=` · просмотрено ${row.scanned}, изменено ${row.changed||0}, пропущено ${row.skipped||0}`;
        if(row.elapsed_ms)summary.textContent+=` · ${row.elapsed_ms} мс`;
        if(row.error)summary.textContent+=' · '+row.error;
        const controls=document.createElement('div');controls.className='file-search-actions';
        if(row.granted){
          controls.append(button(active===row.id?'Отключить контекст':'Сделать активным',()=>{select(active===row.id?null:row.id,row.name);void refresh();}));
          controls.append(row.status==='indexing'?button('Отменить индексацию',()=>void change('/cancel',{id:row.id}))
            :button('Обновить индекс',()=>void change('/index',{id:row.id})));
          controls.append(button('Отозвать доступ',()=>void change('/revoke',{id:row.id})));
        }
        controls.append(button('Удалить пространство и индекс',()=>void change('/delete',{id:row.id})));
        item.append(name,path,summary,controls);list.append(item);
      }
      if(current)get('workspacesOpen').title='Проект: '+current.name;
      if(dialog.open&&data.workspaces.some(row=>row.status==='indexing'))timer=setTimeout(()=>void refresh(),700);
    }catch(e){if(stamp===ticket)status.textContent=e.message;}
  }
  async function change(path,body){
    if(busy)return;
    busy=true;get('workspaceAdd').disabled=true;status.textContent=path==='/choose'?'Выбери папку в системном диалоге…':'';
    try{
      const result=await api(path,body);
      if(path==='/choose'&&result.id)status.textContent='Папка подключена. Для поиска обнови индекс.';
      if(path==='/revoke'||path==='/delete'){
        if(active===body.id)select(null);
        for(const bubble of document.querySelectorAll('[data-workspace-response]')){
          if(bubble.dataset.workspaceResponse===body.id){
            bubble.replaceChildren(document.createTextNode('Контекст проекта удалён.'));
          }
        }
        window.dispatchEvent(new CustomEvent('localmind:workspace-revoked',{detail:{id:body.id}}));
        if(shown===body.id)get('workspaceSource').close();
      }
    }catch(e){status.textContent=e.message;}
    finally{busy=false;get('workspaceAdd').disabled=false;await refresh();}
  }
  async function view(key,hit){
    const pane=get('workspaceSource'), revision=++sourceTicket;
    shown=key;
    get('workspaceSourceTitle').textContent=hit.path;
    get('workspaceSourceText').textContent='Проверяю источник…';
    if(!pane.open)pane.showModal();
    try{
      const data=await api('/'+encodeURIComponent(key)+'/source/'+encodeURIComponent(hit.id));
      if(revision!==sourceTicket||!pane.open)return;
      get('workspaceSourceText').textContent=data.body.split('\n').slice(hit.first-data.first,hit.last-data.first+1).map((line,i)=>`${i+hit.first}  ${line}`).join('\n');
    }catch(e){if(revision===sourceTicket)get('workspaceSourceText').textContent=e.message;}
  }
  get('workspacesOpen').addEventListener('click',()=>{if(!dialog.open)dialog.showModal();void refresh();});
  dialog.addEventListener('close',()=>{clearTimeout(timer);ticket++;});
  get('workspaceSource').addEventListener('close',()=>{sourceTicket++;shown=null;get('workspaceSourceText').textContent='';});
  get('workspaceAdd').addEventListener('click',()=>void change('/choose',{}));
  window.localmindWorkspaces={active:()=>active,refresh,render(host,value){
    if(!value.workspace_id||!value.workspace_sources?.length)return;
    host.dataset.workspaceResponse=value.workspace_id;
    const cards=document.createElement('div');cards.className='file-search-actions';
    for(const hit of value.workspace_sources){
      cards.append(button(`${hit.ref?'['+hit.ref+'] ':''}${hit.path} · строки ${hit.first}–${hit.last}`,
        ()=>void view(value.workspace_id,hit)));
    }
    host.append(cards);
    if(value.workspace_open)void view(value.workspace_id,value.workspace_sources[0]);
  }};
})();
