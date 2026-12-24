// Sous, the kitchen assistant on the login page.
const sous = document.getElementById('sous');
const pupils = document.getElementById('pupils');
const email = document.getElementById('email');
const pw = document.getElementById('password');
const toggle = document.getElementById('toggle');
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

// wave once on load, then blink now and then
setTimeout(() => { sous.classList.remove('wave'); if (!reduce) sous.classList.add('idle'); }, 1300);
if (!reduce) setInterval(() => { sous.classList.add('blink'); setTimeout(() => sous.classList.remove('blink'), 200); }, 4200);

if (email) {  // the public demo has no email and password
  // eyes follow the email as you type
  function look() {
    const t = Math.min(email.value.length / 28, 1);
    pupils.style.transform = `translate(${-5 + t * 10}px, 4px)`;
  }
  email.addEventListener('focus', look);
  email.addEventListener('input', look);
  email.addEventListener('blur', () => pupils.style.transform = '');

  // covers its eyes for the password, peeks when you show it
  pw.addEventListener('focus', () => sous.classList.add(pw.type === 'password' ? 'shy' : 'peek'));
  pw.addEventListener('blur', () => sous.classList.remove('shy', 'peek'));
  toggle.addEventListener('click', () => {
    const show = pw.type === 'password';
    pw.type = show ? 'text' : 'password';
    toggle.textContent = show ? 'Hide' : 'Show';
    toggle.setAttribute('aria-pressed', show);
    sous.classList.toggle('shy', !show); sous.classList.toggle('peek', show);
    pw.focus();
  });
}
document.querySelector('form').addEventListener('submit', () => sous.classList.add('happy'));
