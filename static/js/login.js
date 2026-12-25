const tabLogin = document.getElementById('tab-login');
const tabSignup = document.getElementById('tab-signup');
const loginForm = document.getElementById('login-form');
const signupForm = document.getElementById('signup-form');
const errorBox = document.getElementById('form-error');
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
const authHeaders = {
  'Content-Type': 'application/json',
  'X-CSRF-Token': csrfToken,
};

function showError(msg) {
  errorBox.textContent = msg;
  errorBox.classList.remove('hidden');
}
function clearError() {
  errorBox.classList.add('hidden');
  errorBox.textContent = '';
}

function setMode(mode) {
  clearError();
  const isLogin = mode === 'login';
  tabLogin.classList.toggle('btn-primary', isLogin);
  tabSignup.classList.toggle('btn-primary', !isLogin);
  loginForm.classList.toggle('hidden', !isLogin);
  signupForm.classList.toggle('hidden', isLogin);
}

tabLogin.addEventListener('click', () => setMode('login'));
tabSignup.addEventListener('click', () => setMode('signup'));

loginForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  clearError();
  const email = document.getElementById('login-email').value;
  const password = document.getElementById('login-password').value;
  try {
    const res = await fetch('/auth/login', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json();
    if (data.ok) {
      window.location.href = '/';
    } else {
      showError(data.error || 'Login failed.');
    }
  } catch (err) {
    showError('Network error — please try again.');
  }
});

signupForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  clearError();
  const username = document.getElementById('signup-username').value;
  const email = document.getElementById('signup-email').value;
  const password = document.getElementById('signup-password').value;
  const password2 = document.getElementById('signup-password2').value;
  try {
    const res = await fetch('/auth/signup', {
      method: 'POST',
      headers: authHeaders,
      body: JSON.stringify({ username, email, password, password2 }),
    });
    const data = await res.json();
    if (data.ok) {
      window.location.href = '/';
    } else {
      showError(data.error || 'Sign up failed.');
    }
  } catch (err) {
    showError('Network error — please try again.');
  }
});
