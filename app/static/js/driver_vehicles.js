const addDialog = document.getElementById('vehicle-add-dialog');
const colorPickerNative = window.matchMedia('(max-width: 767px)');

function setupVehicleColorPicker(root) {
  const nativeSelect = root.querySelector('select');
  const dropdown = root.querySelector('.vehicle-color-dropdown');
  const trigger = root.querySelector('.vehicle-color-trigger');
  const display = trigger.lastElementChild;
  const swatch = trigger.querySelector('.vehicle-swatch');
  const menu = root.querySelector('[role=listbox]');
  const options = [...menu.querySelectorAll('[role=option]')];
  const error = root.querySelector('[data-color-error]');
  const customField = root.querySelector('.vehicle-custom-color');
  const customInput = customField.querySelector('input');
  const addCard = root.closest('.vehicle-form-card');
  const menuLimit = parseFloat(getComputedStyle(menu).maxHeight);

  function fitMenu(ensureFirstRow = false) {
    if (!addCard || menu.hidden) return;
    const rowHeight = options[0].offsetHeight;
    const borderHeight = 2 * menu.clientTop;
    const viewport = window.visualViewport;
    const viewportBottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight;
    const container = root.closest('.vehicle-form-card, dialog');
    const availableHeight = () => Math.min(container.getBoundingClientRect().bottom - container.clientTop, viewportBottom)
      - menu.getBoundingClientRect().top;

    if (ensureFirstRow) {
      const missing = rowHeight + borderHeight - availableHeight();
      if (missing > 0) {
        const scroller = container.scrollHeight > container.clientHeight ? container : window;
        scroller.scrollBy(0, Math.ceil(missing));
      }
    }
    const rows = Math.floor((Math.min(menuLimit, availableHeight()) - borderHeight) / rowHeight);
    if (rows > 0 || ensureFirstRow) {
      menu.style.maxHeight = Math.max(1, rows) * rowHeight + borderHeight + 'px';
    }
  }

  if (addCard) {
    addCard.addEventListener('scroll', () => fitMenu());
    addDialog.addEventListener('scroll', () => fitMenu());
    window.addEventListener('scroll', () => fitMenu());
    window.addEventListener('resize', () => fitMenu());
  }

  function update() {
    const chosen = options.find(option => option.dataset.color === nativeSelect.value);
    options.forEach(option => option.setAttribute('aria-selected', String(option === chosen)));
    display.textContent = chosen ? chosen.textContent.trim() : nativeSelect.options[0].text;
    swatch.hidden = !chosen;
    if (chosen) {
      const color = chosen.querySelector('.vehicle-swatch').style.getPropertyValue('--vehicle-swatch');
      swatch.style.setProperty('--vehicle-swatch', color);
    }
    const custom = nativeSelect.value === '__custom__';
    customField.hidden = !custom;
    customInput.disabled = !custom;
    customInput.required = custom;
  }

  function close(restoreFocus = false) {
    menu.hidden = true;
    menu.style.removeProperty('max-height');
    trigger.setAttribute('aria-expanded', 'false');
    if (restoreFocus) trigger.focus();
  }

  function open() {
    menu.hidden = false;
    fitMenu(true);
    trigger.setAttribute('aria-expanded', 'true');
    const selected = options.find(option => option.dataset.color === nativeSelect.value) || options[0];
    if (addCard) menu.scrollTop = selected.offsetTop;
    selected.focus({ preventScroll: Boolean(addCard) });
  }

  trigger.addEventListener('click', () => menu.hidden ? open() : close());
  trigger.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      open();
    }
  });
  menu.addEventListener('click', event => {
    const option = event.target.closest('[role=option]');
    if (!option) return;
    const custom = option.dataset.color === '__custom__';
    nativeSelect.value = option.dataset.color;
    update();
    error.textContent = '';
    trigger.removeAttribute('aria-invalid');
    nativeSelect.dispatchEvent(new Event('change', { bubbles: true }));
    close(true);
    if (custom) customInput.focus();
  });
  menu.addEventListener('keydown', event => {
    const index = options.indexOf(document.activeElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close(true);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const offset = event.key === 'ArrowDown' ? 1 : -1;
      options[(index + offset + options.length) % options.length].focus();
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      options[event.key === 'Home' ? 0 : options.length - 1].focus();
    }
  });
  document.addEventListener('pointerdown', event => {
    if (!root.contains(event.target) && !menu.hidden) close();
  });
  root.addEventListener('focusout', event => {
    if (!root.contains(event.relatedTarget) && !menu.hidden) close();
  });
  nativeSelect.addEventListener('invalid', event => {
    event.preventDefault();
    trigger.setAttribute('aria-invalid', 'true');
    nativeSelect.setAttribute('aria-invalid', 'true');
    error.textContent = '請選擇顏色。';
    if (Array.from(nativeSelect.form.elements).find(field => field.willValidate && !field.validity.valid) === nativeSelect) {
      (dropdown.hidden ? nativeSelect : trigger).focus();
    }
  });

  // Phones use the native select (system wheel / sheet picker); larger screens get the swatch dropdown.
  nativeSelect.addEventListener('change', () => {
    if (!dropdown.hidden) return;
    update();
    error.textContent = '';
    trigger.removeAttribute('aria-invalid');
    nativeSelect.removeAttribute('aria-invalid');
    if (nativeSelect.value === '__custom__') customInput.focus();
  });
  function syncPickerMode() {
    const native = colorPickerNative.matches;
    if (native) close();
    nativeSelect.hidden = !native;
    dropdown.hidden = native;
  }
  colorPickerNative.addEventListener('change', syncPickerMode);
  syncPickerMode();
  update();

  return color => {
    const known = options.some(option => option.dataset.color === color && color !== '__custom__');
    nativeSelect.value = known ? color : color ? '__custom__' : '';
    customInput.value = color && !known ? color : '';
    update();
    error.textContent = '';
    trigger.removeAttribute('aria-invalid');
    nativeSelect.removeAttribute('aria-invalid');
    close();
  };
}

const editDialog = document.getElementById('vehicle-edit-dialog');
const deleteDialog = document.getElementById('vehicle-delete-dialog');
const deleteForm = document.getElementById('vehicle-delete-form');
const deletePlate = document.getElementById('vehicle-delete-plate');
document.querySelectorAll('[data-delete-vehicle]').forEach(button => {
  button.addEventListener('click', () => {
    deleteForm.action = button.dataset.deleteUrl;
    deletePlate.textContent = button.dataset.deleteVehicle;
    deleteDialog.showModal();
  });
});
const editForm = editDialog.querySelector('form');
const colorPickers = [...document.querySelectorAll('.vehicle-color-picker')];
const [, setEditColor] = colorPickers.map(setupVehicleColorPicker);

document.querySelectorAll('[data-vehicle]').forEach(link => {
  link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const vehicle = JSON.parse(link.dataset.vehicle);
    editForm.action = vehicle.action;
    editForm.querySelector('[data-edit-plate]').value = vehicle.plate;
    editForm.elements.brand.value = vehicle.brand;
    editForm.elements.model.value = vehicle.model;
    setEditColor(vehicle.color);
    editDialog.querySelectorAll('.flash.error').forEach(error => error.remove());
    editDialog.showModal();
  });
});
editDialog.querySelector('[data-close-edit]').addEventListener('click', () => editDialog.close());
if (editDialog.hasAttribute('data-open-on-load')) {
  editDialog.showModal();
  const url = new URL(window.location.href);
  url.searchParams.delete('edit');
  window.history.replaceState(window.history.state, '', url);
}

const addForm = document.querySelector('.vehicle-add-form');
const { plate: plateInput, brand, model, color, custom_color: customColor } = addForm.elements;
const colorTrigger = addForm.querySelector('.vehicle-color-trigger');
const requiredMessage = '請填寫這個欄位。';
const fields = [plateInput, brand, model, colorTrigger, customColor];

function fieldMessage(field) {
  const value = field.value.trim();
  if (field === colorTrigger) {
    return color.value ? '' : '請選擇顏色。';
  }
  if (field === customColor) {
    if (field.disabled) return '';
    if (!value) return '請填寫自訂顏色。';
    if (/^#|^(?:rgba?|hsla?)\s*\(/i.test(value)) return '請輸入顏色名稱，例如深灰色。';
    return value.length > 30 ? '顏色名稱最多可輸入 30 字。' : '';
  }
  if (!value) return requiredMessage;
  if (field === plateInput) {
    return value.length < 3 || value.length > 15 || !/^[A-Z0-9]+(?:-[A-Z0-9]+)?$/i.test(value)
      ? '請輸入有效的車牌號碼，例如 ABC-1234。' : '';
  }
  return value.length > 50 ? '最多可輸入 50 字。' : '';
}

function showVehicleFieldError(field, message) {
  document.getElementById(field.getAttribute('aria-describedby')).textContent = message;
  for (const control of field === colorTrigger ? [colorTrigger, color] : [field]) {
    if (message) control.setAttribute('aria-invalid', 'true');
    else control.removeAttribute('aria-invalid');
  }
  return Boolean(message);
}

function refreshVehicleFieldError(field) {
  if (field.hasAttribute('aria-invalid')) showVehicleFieldError(field, fieldMessage(field));
}

plateInput.addEventListener('blur', () => { plateInput.value = plateInput.value.trim().toUpperCase(); });
for (const input of [plateInput, brand, model, customColor]) {
  input.addEventListener('input', () => refreshVehicleFieldError(input));
  input.addEventListener('blur', () => {
    if (input.value.trim() && !input.hasAttribute('aria-invalid')) showVehicleFieldError(input, fieldMessage(input));
  });
}
color.addEventListener('change', () => refreshVehicleFieldError(customColor));
addForm.addEventListener('submit', event => {
  plateInput.value = plateInput.value.trim().toUpperCase();
  const invalid = fields.filter(field => showVehicleFieldError(field, fieldMessage(field)));
  if (invalid.length) {
    event.preventDefault();
    (invalid[0] === colorTrigger && colorTrigger.closest('[hidden]') ? color : invalid[0]).focus();
  }
});
const addCard = addForm.closest('.vehicle-form-card');
const addHeading = document.getElementById('vehicle-add-title');
const addActions = addForm.querySelector('.vehicle-add-actions');
const openAdd = document.getElementById('open-add-vehicle');
const closeAdd = document.getElementById('close-add-vehicle');
const mobile = window.matchMedia('(max-width: 767px)');
const vehicleListPane = document.querySelector('.vehicle-list-pane');

function syncAddForm() {
  const useDialog = mobile.matches;
  if (!useDialog && addDialog.open) addDialog.close();
  (useDialog ? addDialog : addCard).append(addHeading, addForm);
  addHeading.classList.toggle('dialog-title', useDialog);
  addForm.classList.toggle('dialog-body', useDialog);
  addActions.classList.toggle('dialog-actions', useDialog);
  addCard.hidden = useDialog;
  openAdd.hidden = closeAdd.hidden = !useDialog;
  vehicleListPane.tabIndex = useDialog ? -1 : 0;
}

openAdd.addEventListener('click', () => addDialog.showModal());
closeAdd.addEventListener('click', () => addDialog.close());
mobile.addEventListener('change', syncAddForm);
syncAddForm();

const firstInvalid = fields.find(field => field.hasAttribute('aria-invalid'));
if (firstInvalid && mobile.matches) addDialog.showModal();
firstInvalid?.focus();

// Mobile action sheet: one "⋯" per vehicle card relays to that card's own controls.
const actionSheet = document.getElementById('vehicle-actions');
let actionCard = null;
const sheetAction = name => actionSheet.querySelector(`[data-vehicle-action="${name}"]`);
const cardUseButton = card => card.querySelector('form button[type=submit]');
document.querySelectorAll('[data-vehicle-actions]').forEach(button => {
  button.addEventListener('click', () => {
    actionCard = button.closest('.vehicle-card');
    const vehicle = JSON.parse(actionCard.querySelector('[data-vehicle]').dataset.vehicle);
    const useButton = cardUseButton(actionCard);
    document.getElementById('vehicle-actions-title').textContent = vehicle.plate;
    document.getElementById('vehicle-actions-detail').textContent = `${vehicle.brand} ${vehicle.model} · ${vehicle.color}`;
    sheetAction('use').hidden = !useButton;
    sheetAction('use').disabled = Boolean(useButton?.disabled);
    actionSheet.querySelector('[data-vehicle-busy-note]').hidden = !useButton?.disabled;
    sheetAction('delete').hidden = !actionCard.querySelector('[data-delete-vehicle]');
    actionSheet.showModal();
  });
});
sheetAction('use').addEventListener('click', event => {
  const useButton = cardUseButton(actionCard);
  if (!useButton || useButton.disabled) return;
  event.currentTarget.disabled = true;
  event.currentTarget.classList.add('is-loading');
  useButton.form.requestSubmit(useButton);
});
sheetAction('edit').addEventListener('click', () => {
  actionSheet.close();
  actionCard.querySelector('[data-vehicle]').click();
});
sheetAction('delete').addEventListener('click', () => {
  actionSheet.close();
  actionCard.querySelector('[data-delete-vehicle]').click();
});
window.addEventListener('pageshow', event => {
  if (!event.persisted) return;
  sheetAction('use').classList.remove('is-loading');
  if (actionSheet.open) actionSheet.close();
});
