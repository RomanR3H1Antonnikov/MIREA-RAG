const profiles = [{ course: 1, faculty: 'ИРТС' }, { course: 3, faculty: 'ИКБ' }, { course: 2, faculty: 'ИИТ' }];
let chat;
function selectProfile(index) {
  chat?.destroy();
  document.querySelectorAll('[data-profile]').forEach(b => b.classList.toggle('active', Number(b.dataset.profile) === index));
  const profile = profiles[index];
  document.getElementById('profile-description').textContent = `Выбран вымышленный профиль: ${profile.course} курс, ${profile.faculty}. Передача определяется вашим согласием.`;
  chat = new MireaChat({ userContext: profile, showPrivacyBanner: true }); chat.mount(); window._chat = chat;
}
document.querySelectorAll('[data-profile]').forEach(b => b.onclick = () => selectProfile(Number(b.dataset.profile)));
document.getElementById('open-profile-chat').onclick = () => chat.open();
selectProfile(0);
