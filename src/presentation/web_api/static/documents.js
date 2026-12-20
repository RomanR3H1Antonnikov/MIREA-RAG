'use strict';
const docId = id => document.getElementById(id);
let inputMode = 'file', sessionState = null;
const demoProfiles = [{ course: 1, faculty: 'ИРТС' }, { course: 3, faculty: 'ИКБ' }, { course: 2, faculty: 'ИИТ' }];
function textElement(tag, text, className) { const node = document.createElement(tag); node.textContent = text; if (className) node.className = className; return node; }
function consentStatus() { docId('profile-consent-status').textContent = sessionState?.academic ? 'Передача курса и факультета разрешена.' : 'Профиль не передаётся. Можно продолжить без него.'; }
async function documentSession() { sessionState = await api('/session', { method: 'POST' }); docId('external-file-consent').hidden = sessionState.mode !== 'prototype'; consentStatus(); return sessionState; }
const documentReady = documentSession().catch(() => { docId('document-progress').textContent = 'Не удалось подключиться. При отправке попробуем ещё раз.'; return null; });

document.querySelectorAll('[data-input-mode]').forEach(button => button.onclick = () => {
  inputMode = button.dataset.inputMode;
  docId('file-input-panel').hidden = inputMode !== 'file'; docId('text-input-panel').hidden = inputMode !== 'text';
  document.querySelectorAll('[data-input-mode]').forEach(b => { b.classList.toggle('active', b === button); b.setAttribute('aria-pressed', String(b === button)); });
});
docId('document-privacy-open').onclick = async () => {
  try { await documentSession(); docId('document-academic-consent').checked = sessionState.academic; docId('document-privacy-dialog').showModal(); }
  catch (e) { docId('document-progress').textContent = e.message; }
};
docId('document-privacy-close').onclick = () => docId('document-privacy-dialog').close();
docId('document-privacy-save').onclick = async () => {
  const button = docId('document-privacy-save'); button.disabled = true;
  try { const saved = await api('/consent', { method: 'PUT', body: JSON.stringify({ academic: docId('document-academic-consent').checked }) }); sessionState.academic = saved.academic; consentStatus(); docId('document-privacy-dialog').close(); }
  catch (e) { docId('document-consent-error').textContent = e.message; }
  finally { button.disabled = false; }
};

async function encodedFile(file) {
  if (file.size > 2 * 1024 * 1024) throw new Error('Максимальный размер файла — 2 МБ.');
  const bytes = new Uint8Array(await file.arrayBuffer()); let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

function displayResult(result) {
  const root = docId('document-result'); root.replaceChildren(); root.hidden = false;
  const labels = { high: 'Обнаружены опасные признаки', attention: 'Есть признаки, которые стоит перепроверить', no_obvious_indicators: 'Явных подозрительных признаков не обнаружено' };
  root.append(textElement('h2', 'Результат разбора'), textElement('p', result.engine === 'model_assisted' ? 'Содержание разобрано с участием языковой модели. Выводы требуют проверки.' : 'Выполнены локальные проверки. Языковая модель не использовалась.', 'document-help'));
  const check = document.createElement('section'); check.className = 'document-check ' + result.checks.level;
  check.append(textElement('h3', labels[result.checks.level]), textElement('p', result.checks.authenticity_note));
  for (const finding of result.checks.findings) { check.append(textElement('h4', finding.message)); if (finding.evidence) check.append(textElement('blockquote', finding.evidence)); }
  root.append(check);
  root.append(textElement('h3', 'О чём документ'), textElement('p', result.explanation.summary));
  if (result.document.subject) root.append(textElement('p', 'Тема письма: ' + result.document.subject));
  if (result.document.sender) root.append(textElement('p', 'Указан в From: ' + result.document.sender + ' (не проверен)'));
  if (result.checks.dates_in_text.length) root.append(textElement('p', 'Даты в тексте: ' + result.checks.dates_in_text.join(', ') + '. Это могут быть даты издания, а не сроки действий.'));
  root.append(textElement('h3', 'Что можно сделать'));
  const actions = document.createElement('ol');
  for (const action of result.explanation.actions) { const li = textElement('li', action.text); if (action.evidence) li.append(textElement('blockquote', action.evidence)); actions.append(li); }
  root.append(actions);
  if (result.explanation.claims.length) {
    root.append(textElement('h3', 'Сопоставление с базой документов'));
    const statuses = { supported: 'Модель нашла соответствие источнику', contradicted: 'Модель указала возможное расхождение', unknown: 'Подтверждения нет' };
    for (const claim of result.explanation.claims) {
      const section = document.createElement('section'); section.className = 'document-claim';
      section.append(textElement('h4', claim.claim), textElement('p', statuses[claim.status]), textElement('blockquote', claim.document_quote));
      if (claim.source_quote) section.append(textElement('p', 'Фрагмент базы:'), textElement('blockquote', claim.source_quote));
      root.append(section);
    }
  }
  if (result.explanation.reply_draft) {
    root.append(textElement('h3', 'Черновик уточнения'));
    const note = textElement('p', 'Используйте только в проверенном канале связи. Ничего не отправляется автоматически.');
    const textarea = document.createElement('textarea'); textarea.id = 'document-reply-draft'; textarea.value = result.explanation.reply_draft; textarea.setAttribute('aria-label', 'Черновик ответа');
    const copy = textElement('button', 'Копировать черновик'); copy.type = 'button'; copy.className = 'secondary';
    copy.onclick = async () => { try { await navigator.clipboard.writeText(textarea.value); copy.textContent = 'Скопировано'; } catch { copy.textContent = 'Выделите и скопируйте текст вручную'; } };
    root.append(note, textarea, copy);
  }
  if (result.checks.links.length) {
    root.append(textElement('h3', 'Ссылки, найденные в файле'), textElement('p', 'Адреса показаны для проверки. По ним не выполнялись переходы. Совпадение домена не удостоверяет отправителя.'));
    const list = document.createElement('ul');
    const scope = { university_domain: 'домен в зоне mirea.ru; подлинность сообщения не подтверждена', external: 'сторонний домен', invalid: 'некорректный адрес' };
    for (const link of result.checks.links) list.append(textElement('li', link.url + ' — ' + scope[link.domain_scope]));
    root.append(list);
  }
  if (result.sources.length) {
    root.append(textElement('h3', 'Использованный контекст из базы'));
    for (const source of result.sources) {
      const href = safeLink(source.url); if (!href) continue;
      const a = textElement('a', source.title); a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer';
      root.append(a, textElement('p', source.reviewed_at ? 'Версия ' + source.revision + ', проверено ' + new Date(source.reviewed_at).toLocaleDateString('ru-RU') : 'Архивный источник без подтверждённой редакционной проверки.', 'document-help'), textElement('blockquote', source.excerpt));
    }
  }
  const original = document.createElement('details'); original.append(textElement('summary', 'Прочитанный текст · ' + result.text_characters + ' символов'));
  original.append(textElement('pre', result.text_excerpt)); root.append(original);
  const warnings = document.createElement('ul'); warnings.className = 'document-warnings';
  for (const warning of result.warnings) if (warning !== result.checks.authenticity_note) warnings.append(textElement('li', warning));
  root.append(warnings); root.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

docId('document-form').onsubmit = async event => {
  event.preventDefault();
  const button = docId('analyze-document'); if (button.disabled) return;
  button.disabled = true; docId('document-progress').textContent = 'Читаю и проверяю документ…'; docId('document-result').hidden = true;
  let timer;
  try {
    await documentReady; await documentSession();
    const body = { question: docId('document-question').value.trim() || 'Что это значит и что делать?', allow_external: sessionState.mode === 'prototype' && docId('allow-external-document').checked };
    const profile = docId('document-profile').value;
    if (sessionState.academic && profile !== '') body.user_context = demoProfiles[Number(profile)];
    if (inputMode === 'file') {
      const file = docId('document-file').files[0]; if (!file) throw new Error('Выберите файл или переключитесь на вставку текста.');
      body.filename = file.name; body.content_base64 = await encodedFile(file);
    } else {
      body.text = docId('document-text').value.trim(); if (body.text.length < 10) throw new Error('Вставьте хотя бы 10 символов текста.');
    }
    const controller = new AbortController(); timer = setTimeout(() => controller.abort(), 55000);
    const result = await api('/documents/analyze', { method: 'POST', body: JSON.stringify(body), signal: controller.signal });
    displayResult(result); docId('document-progress').textContent = 'Разбор готов';
  } catch (e) { docId('document-progress').textContent = e.name === 'AbortError' ? 'Время ожидания истекло. Попробуйте меньший фрагмент.' : e.message; }
  finally { clearTimeout(timer); button.disabled = false; }
};
