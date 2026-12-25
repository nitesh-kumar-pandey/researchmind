(() => {
  const key = 'researchmind-theme';
  const root = document.documentElement;

  function applyTheme(theme) {
    const activeTheme = theme === 'dark' ? 'dark' : 'light';
    root.dataset.theme = activeTheme;
    document.querySelectorAll('.theme-toggle').forEach((button) => {
      const dark = activeTheme === 'dark';
      button.textContent = dark ? '☀️ Light appearance' : '🌙 Dark appearance';
      button.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
      button.setAttribute('aria-pressed', String(dark));
    });
  }

  let savedTheme = 'light';
  try {
    savedTheme = localStorage.getItem(key) || 'light';
  } catch (error) {
    console.warn('Theme preference could not be read from local storage.', error);
  }
  applyTheme(savedTheme);

  document.addEventListener('DOMContentLoaded', () => {
    applyTheme(root.dataset.theme);
    document.querySelectorAll('.theme-toggle').forEach((button) => {
      button.addEventListener('click', () => {
        const nextTheme = root.dataset.theme === 'dark' ? 'light' : 'dark';
        applyTheme(nextTheme);
        try {
          localStorage.setItem(key, nextTheme);
        } catch (error) {
          console.warn('Theme preference could not be saved to local storage.', error);
        }
      });
    });
  });
})();
