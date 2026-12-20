const chat = new MireaChat({ target: document.getElementById('chat-root') });
chat.mount(); window._chat = chat;
document.querySelectorAll('[data-question]').forEach(button => {
  button.onclick = () => {
    if (chat.isLoading) return;
    chat.prefill(button.dataset.question);
    document.querySelectorAll('[data-question]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
  };
});
chat.inputEl.addEventListener('input', () => {
  document.querySelectorAll('[data-question]').forEach(button => button.setAttribute('aria-pressed', 'false'));
});
