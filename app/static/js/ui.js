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

// Segmented tabs: switch panels in place and keep the choice in the URL (?view=).
document.querySelectorAll('.segmented[role=tablist]').forEach(tablist => {
  const tabs = [...tablist.querySelectorAll('[role=tab]')];
  function select(tab, focus = false) {
    tabs.forEach(t => {
      const on = t === tab;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
    });
    document.querySelectorAll('[data-tab-only]').forEach(el => { el.hidden = el.dataset.tabOnly !== tab.dataset.view; });
    const url = new URL(window.location.href);
    if (tab === tabs[0]) url.searchParams.delete('view'); else url.searchParams.set('view', tab.dataset.view);
    window.history.replaceState(window.history.state, '', url);
    if (focus) tab.focus();
  }
  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', event => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      select(tabs[(i + step + tabs.length) % tabs.length], true);
    });
  });
  tablist.selectTab = view => select(tabs.find(t => t.dataset.view === view) || tabs[0]);
});

// Filter chips: show only the rows whose data-category matches (or data-todo for "todo").
document.querySelectorAll('.chip-group[data-filter-target]').forEach(group => {
  const target = document.querySelector(group.dataset.filterTarget);
  if (!target) return;
  const empty = target.parentElement.querySelector('[data-filter-empty]');
  const chips = [...group.querySelectorAll('[data-filter]')];
  function apply(key) {
    chips.forEach(chip => chip.setAttribute('aria-pressed', String(chip.dataset.filter === key)));
    target.querySelectorAll('[data-category]').forEach(row => {
      row.hidden = !(key === 'all' || (key === 'todo' ? row.hasAttribute('data-todo') : row.dataset.category === key));
    });
    target.querySelectorAll('.record-group').forEach(section => {
      section.hidden = !section.querySelector('[data-category]:not([hidden])');
    });
    const shown = target.querySelector('.record-group') ? '.record-group:not([hidden])' : '[data-category]:not([hidden])';
    if (empty) empty.hidden = Boolean(target.querySelector(shown));
  }
  chips.forEach(chip => chip.addEventListener('click', () => apply(chip.dataset.filter)));
  group.applyFilter = apply;
});

document.querySelectorAll('[data-filter-trigger]').forEach(button => {
  button.addEventListener('click', () => {
    const panel = document.getElementById(button.getAttribute('aria-controls'));
    document.querySelector('.segmented[role=tablist]')?.selectTab(panel.id.replace('panel-', ''));
    const group = document.querySelector(`.chip-group[data-tab-only="${panel.id.replace('panel-', '')}"]`);
    group?.applyFilter(button.dataset.filterTrigger);
    group?.querySelector(`[data-filter="${button.dataset.filterTrigger}"]`)?.focus();
  });
});

// Rating dialog shared by every "評價乘客" button.
const rateDialog = document.getElementById('rate-dialog');
if (rateDialog) {
  const rateForm = rateDialog.querySelector('form');
  document.querySelectorAll('[data-rate-url]').forEach(button => {
    button.addEventListener('click', () => {
      rateForm.reset();
      rateForm.action = button.dataset.rateUrl;
      rateDialog.querySelector('[data-rate-name]').textContent = button.dataset.rateName;
      rateDialog.querySelector('[data-rate-trip]').textContent = button.dataset.rateTrip;
      rateDialog.showModal();
    });
  });
}
document.querySelectorAll('[data-close-dialog]').forEach(button => {
  button.addEventListener('click', () => button.closest('dialog').close());
});

// Generic dialog openers (e.g. the mobile account sheet).
document.querySelectorAll('[data-open-dialog]').forEach(button => {
  button.addEventListener('click', () => document.getElementById(button.dataset.openDialog)?.showModal());
});

// Bottom sheets close when the dimmed backdrop above them is tapped, like iOS sheets.
document.querySelectorAll('dialog.dialog-sheet').forEach(sheet => {
  sheet.addEventListener('click', event => {
    if (event.target !== sheet) return;
    const box = sheet.getBoundingClientRect();
    const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
    if (!inside) sheet.close();
  });
});
