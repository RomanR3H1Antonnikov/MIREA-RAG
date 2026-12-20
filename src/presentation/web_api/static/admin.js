'use strict';
let accessKey = '', current = null, sourceOffset = 0;
const byId = id => document.getElementById(id);
let busy = false;
const sourceFields = document.createElement('fieldset');
sourceFields.className = 'editor-fields';
sourceFields.append(...byId('source-form').childNodes);
byId('source-form').append(sourceFields);
function status(text, error = false) { byId('status').textContent = text; byId('status').classList.toggle('error', error); }
async function request(path, method = 'GET', body) {
  const response = await fetch('/api/admin' + path, { method, headers: { Authorization: 'Bearer ' + accessKey, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) { const message = typeof data.detail === 'string' ? data.detail : 'Проверьте поля формы'; throw new Error(message); }
  return data;
}
async function run(action) {
  if (busy) return;
  busy = true;
  sourceFields.disabled = true;
  byId('console').inert = true;
  byId('console').setAttribute('aria-busy', 'true');
  try { status('Выполняю…'); await action(); status('Готово'); }
  catch (e) { status(e.message, true); }
  finally {
    sourceFields.disabled = false;
    byId('console').inert = false;
    byId('console').removeAttribute('aria-busy');
    busy = false;
  }
}
function reset() { current = null; byId('source-form').reset(); byId('source-url').readOnly = false; byId('editor-title').textContent = 'Новый источник'; byId('versions').replaceChildren(); byId('publish').hidden = true; byId('withdraw').hidden = true; }
async function listSources() {
  const rows = await request('/sources?offset=' + sourceOffset + '&limit=50'); const list = byId('source-list'); list.replaceChildren();
  if (!rows.length) list.textContent = 'Добавьте первый проверенный источник.';
  for (const row of rows) {
    const button = document.createElement('button'); button.textContent = row.title;
    const small = document.createElement('small'); small.textContent = `${row.topic} · черновик v${row.revision} · ${row.published_revision ? 'опубликована v' + row.published_revision : 'не опубликован'}`;
    button.append(small); button.onclick = () => run(() => openSource(row.id)); list.append(button);
  }
  const pager = document.createElement('div'); pager.className = 'toolbar';
  for (const [label, delta, disabled] of [['← Назад', -50, sourceOffset === 0], ['Далее →', 50, rows.length < 50]]) {
    const b = document.createElement('button'); b.className = 'secondary'; b.textContent = label; b.disabled = disabled;
    b.onclick = () => run(async () => { sourceOffset += delta; await listSources(); }); pager.append(b);
  }
  list.append(pager);
}
async function openSource(id) {
  current = await request('/sources/' + id);
  byId('editor-title').textContent = `Редактирование · версия ${current.revision}`;
  byId('source-title').value = current.title; byId('source-url').value = current.url; byId('source-url').readOnly = true;
  byId('source-topic').value = current.topic; byId('source-content').value = current.draft;
  byId('source-expiry').value = current.expires_at?.slice(0, 10) || '';
  byId('publish').hidden = false; byId('withdraw').hidden = !current.published_revision;
  byId('publish').disabled = false;
  const history = byId('versions'); history.replaceChildren();
  for (const version of current.versions) {
    const details = document.createElement('details'); const summary = document.createElement('summary');
    summary.textContent = `Версия ${version.revision} · ${new Date(version.created_at).toLocaleString('ru-RU')}`;
    const pre = document.createElement('pre'); pre.textContent = version.content;
    const button = document.createElement('button'); button.textContent = 'Восстановить как черновик'; button.className = 'secondary';
    button.onclick = () => run(async () => { await request(`/sources/${id}/restore`, 'POST', { revision: current.revision, version: version.revision }); await openSource(id); await listSources(); });
    details.append(summary, pre, button); history.append(details);
  }
}
byId('login-form').onsubmit = e => { e.preventDefault(); accessKey = byId('access-key').value; byId('access-key').value = ''; run(async () => { await listSources(); byId('login').hidden = true; byId('console').hidden = false; byId('logout').hidden = false; }); };
byId('logout').onclick = () => { accessKey = ''; location.reload(); };
byId('new-source').onclick = reset;
byId('source-form').addEventListener('input', () => { if (current) byId('publish').disabled = true; });
byId('source-form').onsubmit = e => { e.preventDefault(); run(async () => {
  const body = { title: byId('source-title').value, url: byId('source-url').value, topic: byId('source-topic').value,
    content: byId('source-content').value, revision: current?.revision || null,
    expires_at: byId('source-expiry').value ? byId('source-expiry').value + 'T23:59:59+03:00' : null };
  const saved = await request('/sources' + (current ? '/' + current.id : ''), current ? 'PUT' : 'POST', body);
  await listSources(); await openSource(saved.id);
}); };
byId('publish').onclick = () => run(async () => { const id = current.id; await request(`/sources/${id}/publish`, 'POST', { revision: current.revision }); await listSources(); await openSource(id); });
byId('withdraw').onclick = () => run(async () => { const id = current.id; await request(`/sources/${id}/withdraw`, 'POST', { revision: current.revision }); await listSources(); await openSource(id); });
async function tickets() {
  const rows = await request('/tickets'); byId('ticket-list').replaceChildren();
  if (!rows.length) byId('ticket-list').textContent = 'Новых обращений нет.';
  for (const row of rows) {
    const article = document.createElement('article'); article.className = 'ticket-row'; const title = document.createElement('h3'); title.textContent = row.id;
    const q = document.createElement('p'); q.textContent = row.question;
    const select = document.createElement('select'); select.setAttribute('aria-label', 'Статус обращения');
    for (const [value, label] of [['new','Новое'],['in_progress','В работе'],['closed','Закрыто']]) { const option = document.createElement('option'); option.value = value; option.textContent = label; select.append(option); } select.value = row.status;
    const assignee = document.createElement('input'); assignee.value = row.assignee; assignee.placeholder = 'Ответственный'; assignee.maxLength = 120; assignee.setAttribute('aria-label', 'Ответственный');
    const answer = document.createElement('textarea'); answer.value = row.response; answer.placeholder = 'Ответ пользователю'; answer.maxLength = 8000; answer.setAttribute('aria-label', 'Ответ пользователю');
    const save = document.createElement('button'); save.textContent = 'Сохранить ответ и статус'; save.onclick = () => run(async () => { await request('/tickets/' + row.id, 'PUT', { status: select.value, assignee: assignee.value, response: answer.value }); });
    article.append(title, q, select, assignee, answer, save); byId('ticket-list').append(article);
  }
}
byId('refresh-tickets').onclick = () => run(tickets);
async function metrics() { const data = await request('/analytics'); byId('metric-list').replaceChildren();
  const outcomeLabels = { answered: 'Дан ответ', fallback: 'Ответ не найден', error: 'Ошибки', disconnected: 'Диалог прерван' };
  const outcomes = Object.entries(data.outcomes).map(([key, value]) => [outcomeLabels[key] || key, value]);
  for (const [label, value] of [['Запросов',data.requests],['Среднее время, с',(data.mean_latency_ms / 1000).toLocaleString('ru-RU', { maximumFractionDigits: 1 })],['Помогло',data.helpful],['Не помогло',data.not_helpful],['Открытых обращений',data.open_tickets],...outcomes]) {
    const el = document.createElement('div'); el.className = 'metric'; const strong = document.createElement('strong'); strong.textContent = value; const span = document.createElement('span'); span.textContent = label; el.append(strong, span); byId('metric-list').append(el);
  }
}
async function events() { const data = await request('/events'); byId('audit-list').replaceChildren(); for (const row of data) { const p = document.createElement('p'); p.textContent = `${new Date(row.created_at).toLocaleString('ru-RU')} · ${row.actor} · ${row.action} · ${row.target_id}`; byId('audit-list').append(p); } }
document.querySelectorAll('[data-tab]').forEach(button => button.onclick = () => run(async () => {
  for (const id of ['knowledge','support','metrics','audit']) byId(id).hidden = id !== button.dataset.tab;
  document.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('active', b === button));
  if (button.dataset.tab === 'support') await tickets(); if (button.dataset.tab === 'metrics') await metrics(); if (button.dataset.tab === 'audit') await events();
}));
