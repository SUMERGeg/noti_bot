'use strict';
(() => {
  const M = MenuCore, list = $('therapy-list'), tabs = $('therapy-tabs').children;
  const names = {cbt:'КПТ', smer:'СМЭР'};
  const fields = {
    cbt: [
      ['situation','Ситуация','Что произошло? Что стало триггером?'],
      ['obsession','Обсессия и страх','Какая мысль меня напугала?'],
      ['before','Тревога в момент ситуации · SUDS 0–100'],
      ['impulse','Импульс и старая реакция','Компульсия или избегание'],
      ['thought','Функциональная мысль','Взгляд наблюдателя и «сомнение в сомнении»'],
      ['behavior','Функциональное поведение','Мой ответ по протоколу ERP'],
      ['outcome','Итог и переоценка','Что я заметила спустя время?'],
      ['after','Тревога через 15–20 минут · SUDS 0–100']
    ],
    smer: [
      ['stage','Этап','Например, внешний триггер'],
      ['situation','Ситуация','Что произошло?'],
      ['thoughts','Мысли','Что я подумала?'],
      ['emotions','Эмоции','Что я почувствовала?'],
      ['reaction','Реакция','Ощущения в теле и мои действия'],
      ['evidence_for','Аргументы за','Что подтверждает мысль?'],
      ['evidence_against','Аргументы против','Что ставит мысль под сомнение?']
    ]
  };
  let day = M.today(), kind = 'cbt', records = [], request = 0;
  const dateText = (date, options) => M.parse(date).toLocaleDateString('ru',options);
  const label = () => dateText(day,{day:'numeric',month:'long'});
  function button(text, cls, click) {
    const b = el('button',cls,text);
    b.type = 'button';
    b.onclick = click;
    return b;
  }

  async function load(date) {
    const id = ++request;
    day = date;
    records = [];
    calendar();
    list.replaceChildren(el('p','hint','Загружаю записи…'));
    try {
      const result = await api('/therapy?start='+M.weekStart(day));
      if (id !== request) return;
      records = result;
      render();
    } catch (e) {
      if (id === request) list.replaceChildren(el('p','error',e.message),
        button('Попробовать снова','text-button',()=>load(day)));
    }
  }

  function calendar() {
    const week = M.weekStart(day), strip = $('therapy-days');
    $('therapy-month').textContent = dateText(day,{month:'long',year:'numeric'});
    strip.replaceChildren();
    days.forEach((name,i)=>{
      const date = M.addDays(week,i);
      const b = button('','day-button',()=>load(date));
      b.setAttribute('aria-pressed',date===day);
      if (date===M.today()) b.classList.add('today');
      const marked = records.some(r=>r.day===date && r.content.kind===kind);
      b.classList.toggle('has-entry',marked);
      b.setAttribute('aria-label',dateText(date,{weekday:'long',day:'numeric',month:'long'})+(marked?', есть записи':''));
      b.append(el('span','',name),el('strong','',M.parse(date).getDate()));
      strip.append(b);
    });
    for (const tab of tabs) {
      const key = tab.dataset.kind;
      const count = records.filter(r=>r.day===day && r.content.kind===key).length;
      tab.textContent = names[key]+(count?' · '+count:'');
      tab.setAttribute('aria-pressed',key===kind);
    }
  }

  function icon(path) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    const line = document.createElementNS(svg.namespaceURI,'path');
    line.setAttribute('d',path);
    svg.append(line);
    return svg;
  }

  function render() {
    calendar();
    const entries = records.filter(r=>r.day===day && r.content.kind===kind);
    const head = el('div','section-head');
    head.append(el('h2','',label()),button('＋ Добавить','button primary compact',()=>edit()));
    list.replaceChildren(head);
    if (!entries.length) {
      const empty = el('div','meal-card therapy-empty');
      empty.append(el('h3','',kind==='cbt'?'Дневник КПТ':'Дневник СМЭР'),
        el('p','hint',kind==='cbt'?'Опиши ситуацию, свою реакцию и итог.':
          'Одна запись — одна ситуация. Если событие развивалось дальше, добавь ещё один этап.'));
      list.append(empty);
    }
    for (const record of entries) {
      const groups = record.content.stages || [record.content];
      const card = el('details','meal-card');
      card.open = entries.length===1;
      const preview = groups[0].situation || groups[0].stage || 'Запись '+(entries.indexOf(record)+1);
      const summary = el('summary');
      const arrow = el('span','therapy-arrow');
      arrow.append(icon('M6 9l6 6 6-6'));
      summary.append(arrow,el('span','',preview.length>75?preview.slice(0,75)+'…':preview));
      card.append(summary);
      groups.forEach((group,i)=>{
        const table = el('table','therapy-table');
        if (kind==='smer') {
          const caption = el('caption','',group.stage || 'Этап '+(i+1));
          if (group.stage) caption.prepend(el('span','',String(i+1)));
          table.append(caption);
        }
        const body = table.createTBody();
        for (const [key,title] of fields[kind]) {
          const value = group[key];
          if (key==='stage' || value==null || value==='') continue;
          const score = key==='before' || key==='after';
          const heading = el('th','',score ? title.split(' · ')[0] : title);
          heading.scope = 'row';
          const cell = el('td');
          if (score) cell.append(el('strong','therapy-score',value+' / 100'));
          else cell.textContent = value;
          body.insertRow().append(heading,cell);
        }
        card.append(table);
      });
      const actions = el('div','therapy-actions');
      const change = button('Редактировать','therapy-edit',()=>edit(record));
      const remove = button('Удалить','therapy-delete',async event=>{
          if (!confirm('Удалить запись за '+label()+' со всеми её полями?')) return;
          const b = event.currentTarget;
          b.disabled = true;
          try {
            await api('/therapy/'+record.id,{method:'DELETE'});
            await load(day);
          } catch (e) { notify(e.message); b.disabled=false; }
        });
      change.prepend(icon('M15 5l4 4M4 20l4.5-1L20 7.5a2.83 2.83 0 0 0-4-4L4.9 14.6 4 20Z'));
      remove.prepend(icon('M3 6h18M9 6V3h6v3M5.5 6l1 13a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2l1-13M10 10v7m4-7v7'));
      actions.append(change,remove);
      card.append(actions);
      list.append(card);
    }
  }

  function edit(record) {
    const dialog = el('dialog','therapy-editor'), form = el('form','dialog-content');
    const head = el('div','dialog-head'), body = el('div','dialog-body');
    const title = names[kind]+' · '+label();
    dialog.setAttribute('aria-label',title);
    const close = button('×','icon-button',()=>dialog.close());
    close.setAttribute('aria-label','Закрыть');
    head.append(el('h2','',title),close);
    const groups = el('div');
    body.append(el('p','hint','Для сохранения заполни все поля.'),groups);

    function addGroup(data={}) {
      const box = el('section','therapy-fields');
      if (kind==='smer') {
        const bar = el('div','section-head');
        const remove = button('Убрать этап','text-button danger-text',()=>{
          if (confirm('Убрать этот этап из записи?')) { box.remove(); numberStages(); }
        });
        bar.append(el('h3'),remove);
        box.append(bar);
      }
      for (const [key,text,hint] of fields[kind]) {
        const field = el('label','',text);
        const score = key==='before' || key==='after';
        const control = el(score || key==='stage'?'input':'textarea');
        if (score) {
          Object.assign(control,{type:'number',inputMode:'numeric',min:0,max:100,step:1});
        } else {
          control.placeholder = hint;
          control.maxLength = 20000;
          if (key!=='stage') control.rows=2;
        }
        control.name = key;
        control.required = true;
        control.oninput = ()=>control.setCustomValidity('');
        control.value = data[key] ?? '';
        field.append(control);
        box.append(field);
      }
      groups.append(box);
      if (kind==='smer') numberStages();
      return box;
    }
    function numberStages() {
      Array.from(groups.children).forEach((box,i)=>{
        box.querySelector('h3').textContent = 'Этап '+(i+1);
        box.querySelector('button').hidden = groups.childElementCount===1;
      });
    }
    if (kind==='smer') {
      (record?.content.stages || [{}]).forEach(addGroup);
      body.append(button('＋ Добавить этап','text-button',()=>addGroup().querySelector('input').focus()));
    } else addGroup(record?.content);

    const error = el('p','error'), actions = el('div','form-actions');
    error.setAttribute('role','alert');
    error.hidden = true;
    const save = el('button','button primary','Сохранить');
    const cancel = button('Отмена','button secondary',()=>dialog.close());
    actions.append(cancel,save);
    form.append(head,body,error,actions);
    form.onsubmit = async event=>{
      event.preventDefault();
      const items = [];
      for (const box of groups.children) {
        const item = {};
        for (const control of box.querySelectorAll('input,textarea')) {
          const value = control.value.trim();
          if (['','-','—','–','...','…','не указано','нет данных'].includes(value.toLowerCase())) {
            control.setCustomValidity('Заполни это поле.');
            control.reportValidity();
            return;
          }
          item[control.name] = control.type==='number'?control.valueAsNumber:value;
        }
        items.push(item);
      }
      const content = kind==='cbt'?{kind,...items[0]}:{kind,stages:items};
      save.disabled = close.disabled = cancel.disabled = true;
      error.hidden = true;
      try {
        await api('/therapy'+(record?'/'+record.id:''),{
          method:record?'PUT':'POST',body:JSON.stringify({day,content})
        });
        dialog.close();
        await load(day);
      } catch (e) {
        error.textContent=e.message;
        error.hidden=false;
        save.disabled = close.disabled = cancel.disabled = false;
      }
    };
    dialog.oncancel=e=>{if(save.disabled)e.preventDefault();};
    dialog.onclose=()=>dialog.remove();
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
  }

  $('therapy').addEventListener('open',()=>load(day));
  const code = $('gpt-code'), status = $('gpt-status'), pair = $('gpt-pair');
  $('gpt-url').value = location.origin+'/mcp';
  for (const field of [code,$('gpt-url')]) field.onclick=()=>field.select();
  let expiry;
  function clearCode() {
    clearTimeout(expiry);
    code.value='';
    code.hidden=true;
    status.textContent='';
  }
  $('gpt-settings').ontoggle=()=>{if(!$('gpt-settings').open)clearCode();};
  pair.onclick=async()=>{
    clearCode();
    pair.disabled=true;
    try {
      const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;
      const data=await api('/chatgpt?zone='+encodeURIComponent(zone),{method:'POST'});
      $('gpt-url').value=data.url;
      code.value=data.code;
      code.hidden=false;
      status.textContent='Часовой пояс дневника — '+zone;
      expiry=setTimeout(clearCode,600000);
    } catch(e) {status.textContent=e.message;}
    finally {pair.disabled=false;}
  };
  $('gpt-revoke').onclick=async()=>{
    if(!confirm('Отключить запись из ChatGPT? Дневники сохранятся.'))return;
    try {
      await api('/chatgpt',{method:'DELETE'});
      clearCode();
      status.textContent='Доступ отключён.';
    } catch(e) {status.textContent=e.message;}
  };
  $('therapy-prev').onclick=()=>load(M.addDays(day,-7));
  $('therapy-next').onclick=()=>load(M.addDays(day,7));
  $('therapy-today').onclick=()=>load(M.today());
  for (const tab of tabs) tab.onclick=()=>{kind=tab.dataset.kind; load(day);};
})();
