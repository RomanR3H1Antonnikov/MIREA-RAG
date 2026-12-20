const labels = { new: 'Новое', in_progress: 'В работе', closed: 'Закрыто' };
async function loadTickets() {
  const rows = await api('/tickets'); const target = document.getElementById('my-tickets'); target.replaceChildren();
  if (!rows.length) target.textContent = 'У вас пока нет обращений.';
  for (const row of rows) {
    const article = document.createElement('article'); article.className = 'ticket-row';
    const title = document.createElement('h3'); title.textContent = row.id;
    const status = document.createElement('span'); status.className = 'badge'; status.textContent = labels[row.status]; title.append(status);
    const question = document.createElement('p'); question.textContent = row.question;
    const response = document.createElement('p'); response.textContent = row.response || 'Ответ сотрудника ещё не добавлен.';
    article.append(title, question, response); target.append(article);
  }
}
async function perform(action) { try { await action(); document.getElementById('ticket-status').textContent = ''; } catch (e) { document.getElementById('ticket-status').textContent = e.message; } }
const ready = api('/session', { method: 'POST' });
perform(async () => { await ready; await loadTickets(); });
document.getElementById('refresh-my-tickets').onclick = () => perform(loadTickets);
document.getElementById('ticket-form').onsubmit = e => { e.preventDefault(); const button = e.target.querySelector('button'); button.disabled = true; perform(async () => { try { await ready; await api('/tickets', { method: 'POST', body: JSON.stringify({ question: document.getElementById('ticket-question').value }) }); document.getElementById('ticket-question').value = ''; await loadTickets(); } finally { button.disabled = false; } }); };
