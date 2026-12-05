const registrationNotice = document.querySelector('.form-success[data-continue-to]');
if (registrationNotice) {
  registrationNotice.scrollIntoView({ block: 'nearest' });
  setTimeout(() => window.location.replace(registrationNotice.dataset.continueTo), 2000);
}

const cancelRide = document.getElementById('cancel-ride');
if (cancelRide) {
  document.getElementById('open-cancel-ride').addEventListener('click', () => cancelRide.showModal());
}

const noDrivers = document.getElementById('no-drivers');
const matchingNotifications = document.getElementById('matching-notifications');
if (noDrivers || matchingNotifications) {
  const matchingTitle = document.getElementById('matching-search');
  setTimeout(() => {
    if (matchingNotifications) {
      matchingTitle.textContent = matchingTitle.dataset.waitingTitle;
      matchingNotifications.hidden = false;
      document.dispatchEvent(new Event('matching-intro-complete'));
      return;
    }
    document.getElementById('matching-radar').classList.add('is-stopped');
    matchingTitle.hidden = true;
    noDrivers.hidden = false;
    document.getElementById('return-to-booking').hidden = false;
  }, 2000);
}

const passwordToggle = document.getElementById('password-toggle');
if (passwordToggle) {
  const password = document.getElementById(passwordToggle.getAttribute('aria-controls'));
  function setVisibility(visible) {
    password.type = visible ? 'text' : 'password';
    passwordToggle.setAttribute('aria-pressed', String(visible));
  }
  function updateToggle() {
    passwordToggle.hidden = password.value.length === 0;
    if (passwordToggle.hidden) setVisibility(false);
  }
  password.addEventListener('input', updateToggle);
  window.addEventListener('pageshow', updateToggle);
  updateToggle();
  passwordToggle.addEventListener('click', () => {
    setVisibility(password.type === 'password');
  });
}

const authForm = document.querySelector('[data-inline-validation]');
if (authForm) {
  const emailFormatError = '請輸入有效的電子郵件。';
  const fields = Array.from(authForm.querySelectorAll('input[aria-describedby]'), input => ({
    input,
    message: document.getElementById(input.getAttribute('aria-describedby'))
  }));

  function showFieldError(input, message, text) {
    input.setAttribute('aria-invalid', 'true');
    message.textContent = text;
  }

  authForm.noValidate = true;
  fields.forEach(({ input, message }) => {
    input.addEventListener('input', () => {
      if (message.textContent === emailFormatError && !input.validity.valid) return;
      input.removeAttribute('aria-invalid');
      message.textContent = '';
    });
    input.addEventListener('blur', () => {
      if (!input.value || !input.validity.typeMismatch) return;
      showFieldError(input, message, emailFormatError);
    });
  });
  authForm.addEventListener('submit', event => {
    authForm.querySelector('.form-error').textContent = '';
    for (const { input, message } of fields) {
      if (input.validity.valueMissing) showFieldError(input, message, '請填寫這個欄位。');
    }
    const invalid = fields.find(({ input }) => !input.validity.valid)?.input;
    if (invalid) {
      event.preventDefault();
      if (invalid.validity.valueMissing) invalid.focus();
      else if (document.activeElement === invalid) invalid.blur();
    }
  });
}

const loginForm = document.getElementById('login-form');
if (loginForm) {
  const button = loginForm.querySelector('[type=submit]');
  const error = loginForm.querySelector('.form-error');
  loginForm.addEventListener('submit', async event => {
    if (event.defaultPrevented) return;
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    button.classList.add('is-loading');
    try {
      const response = await fetch(loginForm.action, {
        method: 'POST',
        body: new URLSearchParams(new FormData(loginForm))
      });
      if (!response.ok) throw new Error('Login request failed');
      if (response.redirected) {
        window.location.assign(response.url);
        return;
      }
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      error.textContent = page.querySelector('.form-error')?.textContent.trim() || '登入失敗，請稍後再試。';
    } catch {
      error.textContent = '登入失敗，請稍後再試。';
    } finally {
      button.disabled = false;
      button.classList.remove('is-loading');
    }
  });
}

const driverRole = document.getElementById('driver-role');
if (driverRole) {
  const licenseField = document.getElementById('license-field');
  const license = licenseField.querySelector('input');
  const syncLicense = () => {
    licenseField.hidden = !driverRole.checked;
    license.required = driverRole.checked;
    if (!driverRole.checked) {
      license.removeAttribute('aria-invalid');
      licenseField.querySelector('.field-error').textContent = '';
    }
  };
  driverRole.addEventListener('change', syncLicense);
  window.addEventListener('pageshow', syncLicense);
  syncLicense();
}

document.addEventListener('submit', event => {
  if (event.defaultPrevented || event.target.method !== 'post') return;
  const form = event.target;
  if (form.getAttribute('aria-busy') === 'true') {
    event.preventDefault();
    return;
  }
  form.setAttribute('aria-busy', 'true');
  event.submitter?.classList.add('is-loading');
});

window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[aria-busy]').forEach(form => form.removeAttribute('aria-busy'));
  document.querySelectorAll('.is-loading').forEach(button => button.classList.remove('is-loading'));
});
