let pinoutRendered = false;

// ===== PINOUT =====
const PINOUT_DEFS = [
  // Pair 1: Pin 1 & Pin 2
  { pin: 1, name: "3v3 Power", sub: "3.3V DC", type: "pwr3", isPwr: true },
  { pin: 2, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 2: Pin 3 & Pin 4
  { pin: 3, name: "GPIO 2", sub: "SDA / I2C1", type: "i2c", gpio: 2, device: "OLED SDA" },
  { pin: 4, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 3: Pin 5 & Pin 6
  { pin: 5, name: "GPIO 3", sub: "SCL / I2C1", type: "i2c", gpio: 3, device: "OLED SCL" },
  { pin: 6, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 4: Pin 7 & Pin 8
  { pin: 7, name: "GPIO 4", sub: "GPCLK0", type: "gpio", gpio: 4 },
  { pin: 8, name: "GPIO 14", sub: "TXD / UART", type: "uart", gpio: 14 },
  // Pair 5: Pin 9 & Pin 10
  { pin: 9, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 10, name: "GPIO 15", sub: "RXD / UART", type: "uart", gpio: 15 },
  // Pair 6: Pin 11 & Pin 12
  { pin: 11, name: "GPIO 17", sub: "General IO", type: "gpio", gpio: 17 },
  { pin: 12, name: "GPIO 18", sub: "PWM0_CHAN2", type: "pcm", gpio: 18, device: "🌀 Fan PWM" },
  // Pair 7: Pin 13 & Pin 14
  { pin: 13, name: "GPIO 27", sub: "General IO", type: "gpio", gpio: 27 },
  { pin: 14, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 8: Pin 15 & Pin 16
  { pin: 15, name: "GPIO 22", sub: "General IO", type: "gpio", gpio: 22 },
  { pin: 16, name: "GPIO 23", sub: "Tachometer input", type: "gpio", gpio: 23, device: "🌀 Fan tach" },
  // Pair 9: Pin 17 & Pin 18
  { pin: 17, name: "3v3 Power", sub: "3.3V DC", type: "pwr3", isPwr: true },
  { pin: 18, name: "GPIO 24", sub: "Signal output", type: "gpio", gpio: 24, device: "🔔 Buzzer I/O" },
  // Pair 10: Pin 19 & Pin 20
  { pin: 19, name: "GPIO 10", sub: "MOSI / SPI0", type: "spi", gpio: 10, device: "💡 WS2813 DIN" },
  { pin: 20, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true, device: "⏚ Breadboard ground" },
  // Pair 11: Pin 21 & Pin 22
  { pin: 21, name: "GPIO 9", sub: "MISO / SPI0", type: "spi", gpio: 9 },
  { pin: 22, name: "GPIO 25", sub: "Input", type: "gpio", gpio: 25, device: "👁️ PIR OUT" },
  // Pair 12: Pin 23 & Pin 24
  { pin: 23, name: "GPIO 11", sub: "SCLK / SPI0", type: "spi", gpio: 11 },
  { pin: 24, name: "GPIO 8", sub: "CE0 / SPI0", type: "spi", gpio: 8 },
  // Pair 13: Pin 25 & Pin 26
  { pin: 25, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 26, name: "GPIO 7", sub: "CE1 / SPI0", type: "spi", gpio: 7 },
  // Pair 14: Pin 27 & Pin 28
  { pin: 27, name: "GPIO 0", sub: "ID_SD (EEPROM)", type: "i2c", gpio: 0 },
  { pin: 28, name: "GPIO 1", sub: "ID_SC (EEPROM)", type: "i2c", gpio: 1 },
  // Pair 15: Pin 29 & Pin 30
  { pin: 29, name: "GPIO 5", sub: "General IO", type: "gpio", gpio: 5 },
  { pin: 30, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 16: Pin 31 & Pin 32
  { pin: 31, name: "GPIO 6", sub: "General IO", type: "gpio", gpio: 6 },
  { pin: 32, name: "GPIO 12", sub: "PWM0", type: "pcm", gpio: 12 },
  // Pair 17: Pin 33 & Pin 34
  { pin: 33, name: "GPIO 13", sub: "PWM1", type: "pcm", gpio: 13 },
  { pin: 34, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 18: Pin 35 & Pin 36
  { pin: 35, name: "GPIO 19", sub: "PCM FS", type: "pcm", gpio: 19 },
  { pin: 36, name: "GPIO 16", sub: "GPIO", type: "gpio", gpio: 16 },
  // Pair 19: Pin 37 & Pin 38
  { pin: 37, name: "GPIO 26", sub: "General IO", type: "gpio", gpio: 26 },
  { pin: 38, name: "GPIO 20", sub: "PCM DIN", type: "pcm", gpio: 20 },
  // Pair 20: Pin 39 & Pin 40
  { pin: 39, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 40, name: "GPIO 21", sub: "PCM DOUT", type: "pcm", gpio: 21 }
];

let gpioState = {};
let selectedPin;

const MODULE_PINS = {fan: [12,16], buzzer: [18], led: [19], pir: [22], oled: [3, 5]};
function highlightConnections(pins) {
  document.querySelectorAll('[data-pin]').forEach(el => el.classList.toggle('connection-selected', pins.includes(Number(el.dataset.pin))));
  document.querySelectorAll('[data-device]').forEach(el => {
    const active = MODULE_PINS[el.dataset.device].some(pin => pins.includes(pin));
    el.classList.toggle('connection-selected', active);
    el.querySelector('.module-select').setAttribute('aria-pressed', String(active));
  });
}
function selectModule(key) {
  showPinInfo(MODULE_PINS[key][0]);
  highlightConnections(MODULE_PINS[key]);
}
function renderPinout() {
  const board = document.getElementById('pinout-board');
  const showAllPins = document.getElementById('show-all-pins').checked;
  board.innerHTML = renderPinoutRows(PINOUT_DEFS, renderPinButton,
                                     (left, right) => showAllPins || left.device || right.device);
  pinoutRendered = true;
  updatePinoutState(gpioState);
}

function renderPinButton(pin) {
  return `<button type="button" data-pin="${pin.pin}" class="pin-circle p-${pin.type} ${pin.pin === 1 ? 'rect' : ''}"
    aria-label="Pin ${pin.pin} ${pin.name}" onmouseover="showPinInfo(${pin.pin})"
    onfocus="showPinInfo(${pin.pin})" onclick="showPinInfo(${pin.pin})">
    ${pin.pin}
  </button>`;
}

function showPinInfo(pinNum, highlight = true) {
  selectedPin = pinNum;
  if (highlight) highlightConnections([pinNum]);
  const pin = PINOUT_DEFS[pinNum - 1];
  const state = gpioState[pin.gpio];
  let info = `<b>Pin ${pin.pin}</b>`;
  if (pin.name) info += `: ${pin.name} (${pin.sub})`;
  if (pin.device) info += ` • <span style="color:var(--sensor-green)">Wired device: ${pin.device}</span>`;
  if (state) {
    const level = { hi: 'High (1)', lo: 'Low (0)' }[state.level] || 'Unknown';
    info += ` • Mode: <b>${gpioModeLabel(state.mode)}</b> • Level: <b>${level}</b>`;
  } else if (pin.isPwr) {
    info += ' • Power';
  } else if (pin.isGnd) {
    info += ' • Ground (GND)';
  }
  document.getElementById('pin-info-text').innerHTML = info;
}

function gpioModeLabel(mode) {
  const labels = {ip: 'Input', op: 'Output', no: 'Unconfigured'};
  return labels[mode] || (/^a[0-9]+$/i.test(mode) ? 'Alt function ' + mode.slice(1) : 'Unknown');
}
function updatePinoutState(states) {
  gpioState = states;
  if (!pinoutRendered) return;

  for (const pin of PINOUT_DEFS) {
    const tag = document.getElementById(`pin-tag-${pin.pin}`);
    if (!tag) continue;
    const state = gpioState[pin.gpio];
    if (pin.device) {
      tag.className = 'pin-tag active-dev';
      tag.textContent = pin.device;
    } else if (state) {
      tag.className = 'pin-tag ' + (state.level === 'hi' ? 'hi' : 'lo');
      tag.textContent = `${gpioModeLabel(state.mode)}:${({hi: '1', lo: '0'})[state.level] || '—'}`;
    } else {
      tag.className = '';
      tag.textContent = '';
    }
  }
  if (selectedPin !== undefined) showPinInfo(selectedPin, false);
}

// ===== VIRTUAL LEDS =====
let _rainbowStep = 0;
let _rainbowTimer = null;
function rainbowWheel(pos) {
  pos = 255 - (pos & 255);
  if (pos < 85)  return [255 - pos*3, 0, pos*3];
  if (pos < 170) { pos -= 85; return [0, pos*3, 255 - pos*3]; }
  pos -= 170; return [pos*3, 255 - pos*3, 0];
}
function setVled(idx, r, g, b) {
  const el = document.getElementById('vled-' + idx);
  if (!el) return;
  if (r === 0 && g === 0 && b === 0) {
    el.style.background = '#1a1a1a';
    el.style.setProperty('--vled-color', 'transparent');
    el.classList.remove('on');
  } else {
    const hex = '#' + [r,g,b].map(v => v.toString(16).padStart(2,'0')).join('');
    el.style.background = hex;
    el.style.setProperty('--vled-color', hex);
    el.classList.add('on');
  }
}
function startVledRainbow() {
  if (_rainbowTimer) return;
  _rainbowTimer = setInterval(() => {
    const c1 = rainbowWheel(_rainbowStep);
    const c2 = rainbowWheel(_rainbowStep + 128);
    setVled(0, ...c1);
    setVled(1, ...c2);
    _rainbowStep = (_rainbowStep + 4) % 256;
  }, 60);
}
function stopVledRainbow() {
  if (_rainbowTimer) { clearInterval(_rainbowTimer); _rainbowTimer = null; }
}

// ===== STATUS POLL =====
let statusBusy = false;
async function updateStatus() {
  if (statusBusy) return;
  statusBusy = true;
  const badge = document.getElementById('connection-status');
  try {
    const res = await fetch('/api/status', {signal: AbortSignal.timeout(5000)});
    if (!res.ok) throw new Error('Status unavailable');
    const data = await res.json();
    document.body.classList.remove('data-stale');
    badge.textContent = 'Connected';
    badge.title = 'Updated: ' + new Date().toLocaleTimeString('en-GB');

    // System stats

    const hardware = data.hardware || {};
    // PIR banner
    const pirBanner = document.getElementById('pir-banner');
    const pirText   = document.getElementById('pir-text');
    const pirCard   = document.getElementById('pir-module-card');
    const pirStatus = document.getElementById('pir-module-status');
    if (hardware.pir) {
      pirBanner.classList.remove('active');
      pirCard.classList.remove('pir-highlight');
      pirText.textContent = hardware.pir;
      pirStatus.textContent = hardware.pir;
    } else if (data.pir_state) {
      pirBanner.classList.add('active');
      pirText.textContent   = 'Motion detected';
      pirCard.classList.add('pir-highlight');
      pirStatus.textContent = 'Motion detected';
      pirStatus.style.color = 'var(--sensor-green)';
    } else {
      pirBanner.classList.remove('active');
      pirText.textContent   = 'No motion';
      pirCard.classList.remove('pir-highlight');
      pirStatus.textContent = 'Waiting…';
      pirStatus.style.color = '';
    }
    document.getElementById('stat-pir-count').textContent = data.pir_count;
    document.getElementById('stat-pir-last').textContent  = data.pir_last;
    document.getElementById('chk-auto-alarm').checked     = data.auto_alarm;

    document.getElementById('fan-power-state').textContent =
      hardware.tachometer ? hardware.tachometer : data.fan_rpm > 0 ? 'Running' :
      data.fan_rpm === 0 && data.fan_pwm > 0 ? 'No rotation' :
      data.fan_rpm === 0 && data.fan_pwm === 0 ? 'Stopped' : 'Unknown';

    // Fan stats
    document.getElementById('fan-temp').textContent  = data.cpu_temp ? data.cpu_temp + '°C' : '-';
    document.getElementById('fan-state').textContent = data.fan_state === null ? '-' : 'Level ' + data.fan_state + '/4';
    document.getElementById('fan-auto').disabled = data.fan_state === null;
    document.getElementById('fan-on').disabled = data.fan_state === null;
    document.getElementById('fan-off').disabled = data.fan_state === null;
    document.getElementById('fan-pwm').textContent = data.fan_pwm ?? '-';
    document.getElementById('fan-rpm').textContent = data.fan_rpm ?? '-';
    updatePinoutState(data.gpio || {});

    // Virtual LEDs
    const mode = hardware.spi ? 'unknown' : data.led_mode;
    const slider = document.getElementById('led-brightness');
    if (document.activeElement !== slider) {
      slider.value = data.led_brightness;
      document.getElementById('brightness-value').textContent = data.led_brightness + '%';
    }
    slider.disabled = Boolean(hardware.spi && hardware.spi === 'SPI unavailable');
    document.getElementById('led-hardware-status').textContent = hardware.spi || 'SPI available';
    document.getElementById('buzzer-hardware-status').textContent = hardware.buzzer || 'GPIO available';
    document.querySelectorAll('[onclick^="triggerBuzzer"]').forEach(button => button.disabled = Boolean(hardware.buzzer));
    document.getElementById('chk-auto-alarm').disabled = Boolean(hardware.pir);
    const color = (data.led_color || []).join(',');
    let ledLabel = mode === 'unknown' ? 'State unconfirmed' : mode === 'rainbow' ? 'Rainbow' : mode === 'off' ? 'Off' : 'Custom colour';
    document.querySelectorAll('.led-presets button').forEach(button => {
      const active = button.dataset.ledMode === mode || (mode === 'color' && button.dataset.ledColor === color);
      button.setAttribute('aria-pressed', String(active));
      if (active && mode === 'color') ledLabel = button.textContent;
    });
    document.getElementById('led-mode-label').textContent = ledLabel;
    const preview = document.getElementById('led-preview');
    preview.classList.toggle('rainbow', mode === 'rainbow');
    preview.style.backgroundColor = mode === 'color' ? `rgb(${color})` : '';

    if (mode === 'rainbow') {
      startVledRainbow();
    } else {
      stopVledRainbow();
      if (mode === 'color' && data.led_color) {
        const [r,g,b] = data.led_color;
        setVled(0, r, g, b);
        setVled(1, r, g, b);
      } else {
        setVled(0, 0, 0, 0);
        setVled(1, 0, 0, 0);
      }
    }

  } catch (e) {
    badge.textContent = 'Disconnected';
    document.body.classList.add('data-stale');
    console.error('Update error:', e);
  } finally { statusBusy = false; }
}

async function sendControl(path, payload, statusId = 'control-status') {
  const status = document.getElementById(statusId);
  try {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    status.textContent = '';
    return true;
  } catch (error) {
    status.textContent = error.message;
    return false;
  }
}

async function setOled(mode) {
  if (await sendControl('/api/oled', {mode}, 'oled-control-status')) {
    document.getElementById('oled-control-status').textContent =
      {countdown: 'Showing outage countdown', status: 'Showing live system status', dance: 'Playing pixel dance', clear: 'Display cleared'}[mode];
  }
}

async function sendOledMarquee(event) {
  event.preventDefault();
  const input = document.getElementById('oled-marquee-text');
  const text = input.value.trim();
  const status = document.getElementById('oled-control-status');
  if (!text) {
    status.textContent = 'Enter text to scroll';
    input.focus();
    return false;
  }
  if (await sendControl('/api/oled', { mode: 'marquee', text }, 'oled-control-status')) {
    status.textContent = `Scrolling: ${text}`;
  }
  return false;
}

async function setFan(enabled) {
  await sendControl('/api/fan', enabled === 'auto' ? {mode:'auto'} : { enabled }, 'fan-control-status');
  await updateStatus();
}

function triggerBuzzer(mode) {
  return sendControl('/api/buzzer/' + mode);
}

function setLedMode(mode) {
  return sendControl('/api/leds/' + mode, undefined, 'led-control-status');
}

function setLedColor(r, g, b) {
  return sendControl('/api/leds/color', { r, g, b }, 'led-control-status');
}

async function setBrightness(value) {
  await sendControl('/api/leds/brightness', {value}, 'led-control-status');
  await updateStatus();
}
async function toggleAutoAlarm(enabled) {
  if (!await sendControl('/api/alarm_mode', { enabled })) {
    updateStatus();
  }
}


function serviceRow(name, service, container, icons, check, checksFailed, hostMonitoring = true) {
  const row = document.createElement('li');
  row.className = 'service-row';
  if (container?.name) row.dataset.container = container.name;
  const iconAliases = {
    'mdi-robot': 'hermes-agent',
    'dozzle-agent': 'dozzle',
    'portainer_agent': 'portainer',
    'beszel-agent': 'beszel',
    'pi-dashboard': 'raspberry-pi',
    'pi5-dashboard': 'raspberry-pi',
    'homeassistant': 'home-assistant',
    'speedtest': 'speedtest-tracker',
  };
  const iconKey = service?.icon ?? container?.name;
  const configuredIcon = icons.has(iconKey) ? iconKey : iconAliases[iconKey];
  const iconName = icons.has(configuredIcon) ? configuredIcon : 'docker';
  const initial = document.createElement('span');
  initial.className = 'service-icon';
  initial.setAttribute('aria-hidden', 'true');
  initial.textContent = name.slice(0, 1).toUpperCase();
  if (icons.has(iconName)) {
    const icon = document.createElement('img');
    icon.className = 'service-icon';
    icon.width = 26;
    icon.height = 26;
    icon.alt = '';
    icon.src = '/icons/' + encodeURIComponent(iconName) + '.png';
    icon.addEventListener('error', () => icon.replaceWith(initial), {once: true});
    row.append(icon);
  } else {
    row.append(initial);
  }
  const title = document.createElement(service?.href ? 'a' : 'span');
  title.className = 'service-name';
  title.textContent = name;
  title.title = name;
  if (service?.href) {
    title.href = service.href;
    title.target = "_blank";
    title.rel = "noopener";
    row.classList.add('clickable');
    row.addEventListener('click', event => {
      if (event.target.closest('a, button')) return;
      const selection = window.getSelection();
      if (selection && !selection.isCollapsed && row.contains(selection.anchorNode)) return;
      title.click();
    });
  }
  row.append(title);
  if (service?.description) {
    const description = document.createElement('span');
    description.className = 'service-description';
    description.textContent = service.description;
    description.title = service.description;
    row.append(description);
  }
  const monitor = service?.href && service.siteMonitor !== false;
  const badges = document.createElement('div');
  badges.className = 'service-badges';
  if (container) {
    const status = document.createElement('span');
    const unhealthy = container.status.includes('(unhealthy)');
    const starting = container.status.includes('(health: starting)');
    const labels = {
      running: 'Running', exited: 'Stopped', created: 'Created',
      paused: 'Paused', restarting: 'Restarting', dead: 'Failed', missing: 'Missing',
    };
    status.className = 'service-state' + (container.state === 'running' && !unhealthy && !starting ? ' running' : '');
    status.textContent = 'Docker · ' + (unhealthy ? 'Unhealthy' : starting ? 'Starting' : labels[container.state] ?? container.state);
    status.title = container.status;
    badges.append(status);
  }
  if (monitor) {
    const label = document.createElement('button');
    label.type = 'button';
    const stale = checksFailed || !check || Date.now() / 1000 - check.updated_at > 120;
    const causes = {
      dns: 'DNS error', timeout: 'Timed out', tls: 'TLS error',
      connection: 'Connection failed', protocol: 'Invalid response',
      http: 'Unexpected status',
    };
    const retrying = check?.available && Boolean(check.failure);
    label.className = 'service-check' + (stale ? ' stale' : retrying ? ' retrying' : check.available ? ' available' : '');
    const failure = check?.failure === 'http'
      ? String(check.status) + ' · ' + causes.http
      : causes[check?.failure] ?? 'Unavailable';
    const result = retrying ? failure + ' · Retrying'
      : check?.available ? 'Available · ' + check.latency_ms + ' ms' : failure;
    label.textContent = 'HTTP · ' + (check ? result : 'Awaiting check');
    if (stale && check) label.textContent += ' · ' + formatSampleTime(check.updated_at);
    if (check) label.dataset.checkedAt = check.updated_at;
    label.title = label.textContent + (check?.status && check.failure !== 'http' ? ' · HTTP ' + check.status : '');
    if (retrying) label.title += ' (' + check.failures + '/' + check.failure_threshold + ' failed checks)';
    label.addEventListener('click', () => {
      document.getElementById('http-details-title').textContent = name;
      document.getElementById('http-details-content').textContent = [
        label.title,
        check ? 'Last check: ' + new Date(check.updated_at * 1000).toLocaleString() : '',
        check?.unavailable_since ? 'Outage started: ' + new Date(check.unavailable_since * 1000).toLocaleString() : '',
      ].filter(Boolean).join('\n');
      document.getElementById('http-details').showModal();
    });
    badges.append(label);
  }
  if (badges.childElementCount) row.append(badges);
  const usage = document.createElement('div');
  usage.className = 'service-usage';
  for (const [label, value] of [
    ['CPU', container?.cpu], ['MEM', container?.memory],
    ['RX', container?.rx], ['TX', container?.tx],
  ]) {
    const item = document.createElement('span');
    const caption = document.createElement('small');
    caption.textContent = label;
    const amount = document.createElement('b');
    amount.textContent = value ?? '—';
    amount.title = amount.textContent;
    item.append(caption, amount);
    usage.append(item);
  }
  if (hostMonitoring) row.append(usage);
  return row;
}

let bookmarksSignature;

function renderBookmarks(groups, icons) {
  const signature = JSON.stringify([groups, [...icons]]);
  if (signature === bookmarksSignature) return;
  bookmarksSignature = signature;
  const root = document.getElementById('dashboard-bookmarks');
  const expanded = new Map([...root.querySelectorAll('details')].map(group => [group.dataset.group, group.open]));
  const pinned = document.createElement('ul');
  pinned.className = 'bookmark-pinned';
  pinned.setAttribute('aria-label', 'Pinned bookmarks');
  const sections = [];

  for (const group of groups) {
    for (const [title, entries] of Object.entries(group)) {
      const section = document.createElement('details');
      section.className = 'bookmark-group';
      section.dataset.group = title;
      section.open = expanded.get(title) ?? sections.length === 0;
      const heading = document.createElement('summary');
      heading.textContent = title;
      const list = document.createElement('ul');

      for (const entry of entries ?? []) {
        for (const [name, [bookmark]] of Object.entries(entry)) {
          const item = document.createElement('li');
          const link = document.createElement('a');
          link.href = bookmark.href;
          link.target = '_blank';
          link.rel = 'noopener';
          if (bookmark.pinned && icons.has(bookmark.icon)) {
            const icon = document.createElement('img');
            icon.src = '/icons/' + encodeURIComponent(bookmark.icon) + '.png';
            icon.alt = '';
            icon.width = icon.height = 14;
            link.append(icon);
          }
          link.append(name);
          item.append(link);
          (bookmark.pinned ? pinned : list).append(item);
        }
      }
      if (list.childElementCount) {
        section.append(heading, list);
        sections.push(section);
      }
    }
  }

  root.replaceChildren(...(pinned.childElementCount ? [pinned] : []), ...sections);
}

function formatSampleTime(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString('en-GB');
}

function renderHostHistory(history) {
  const now = Date.now() / 1000;
  const peaks = [];
  for (const [key, index, unit] of [['cpu', 1, '%'], ['ram', 2, '%'], ['temp', 3, ' °C']]) {
    const chart = document.getElementById('host-' + key + '-history');
    const buckets = new Map();
    for (const sample of history) {
      const column = 60 - Math.floor((now - sample[0]) / 60);
      if (column < 1 || column > 60 || sample[index] == null) continue;
      const previous = buckets.get(column);
      if (!previous || sample[index] > previous[index]) buckets.set(column, sample);
    }
    const bars = [...buckets].map(([column, sample]) => {
      const bar = document.createElement('span');
      bar.style.gridColumn = column;
      bar.style.height = Math.min(100, Math.max(0, sample[index])) + '%';
      bar.title = formatSampleTime(sample[0]) + ' · ' + sample[index] + unit;
      return bar;
    });
    const peak = bars.length ? Math.max(...[...buckets.values()].map(sample => sample[index])) : null;
    if (peak !== null) peaks.push(key.toUpperCase() + ' ' + peak + unit);
    chart.replaceChildren(...bars);
    chart.setAttribute('aria-label', key.toUpperCase() + ' over the last hour' +
      (peak !== null ? ' · peak ' + peak + unit : ' · no data yet'));
  }
  const peakLabel = document.getElementById('host-history-peaks');
  peakLabel.hidden = !peaks.length;
  peakLabel.textContent = 'Peak: ' + peaks.join(' · ');
  document.getElementById('host-history-empty').hidden = peaks.length > 0;
}

let lastHostUpdate;
async function updateHostResources() {
  let sample;
  try {
    const response = await fetch('/api/resources', {signal: AbortSignal.timeout(5000)});
    if (!response.ok) throw new Error(response.status);
    sample = await response.json();
  } catch {
    sample = null;
  }
  const data = sample?.resources;
  if (data) lastHostUpdate = data.updated_at;
  const stale = !data || sample.stale || Date.now() / 1000 - data.updated_at > 60;
  const status = document.getElementById('host-freshness');
  status.closest('.host-card').classList.toggle('data-stale', stale);
  status.hidden = !stale;
  status.textContent = lastHostUpdate
    ? 'Stale data · ' + formatSampleTime(lastHostUpdate) : 'Host metrics unavailable';
  if (Array.isArray(sample?.history)) renderHostHistory(sample.history);
  if (!data) return;
  document.getElementById('host-cpu-temp').textContent = data.cpu_temp == null ? 'Unavailable' : data.cpu_temp + ' °C';
  const throttled = document.getElementById('host-throttled');
  const flags = Number.parseInt(data.throttled, 16);
  const conditions = ['Undervoltage', 'Frequency capped', 'Throttled', 'Temperature limit'];
  const active = conditions.filter((_, bit) => flags & (1 << bit));
  const previous = conditions.filter((_, bit) => flags & (1 << (bit + 16)));
  throttled.textContent = !Number.isFinite(flags) ? 'Unavailable' : active.length ? active.join(', ') :
    previous.length ? 'Past event · ' + previous.join(', ') : 'No';
  throttled.title = Number.isFinite(flags) ? data.throttled + (previous.length ? ' · Since boot: ' + previous.join(', ') : '') : '';
  const uptime = data?.uptime_seconds;
  const minutes = Math.floor(uptime / 60);
  const days = Math.floor(minutes / 1440);
  const duration = [days ? days + ' d' : '', Math.floor(minutes / 60) % 24 + ' h', minutes % 60 + ' min'];
  document.getElementById('host-uptime').textContent = uptime == null ? '—' : duration.filter(Boolean).join(' ');
  document.getElementById('host-load').textContent =
    data?.load_average?.map(value => value.toFixed(2)).join(' / ') ?? '—';
  const gib = bytes => (bytes / 1073741824).toFixed(1);
  const values = [
    ['cpu', data.cpu_percent],
    ...['ram', 'disk'].map(key => {
      const usage = data[key];
      document.getElementById('host-' + key + '-capacity').textContent =
        usage ? gib(usage.used) + ' / ' + gib(usage.total) + ' GiB' : '—';
      return [key, usage?.total ? 100 * usage.used / usage.total : null];
    }),
  ];
  for (const [key, percent] of values) {
    document.getElementById('host-' + key).textContent =
      percent == null ? '—' : Number(percent.toFixed(1)) + '%';
    const fill = Math.min(100, Math.max(0, percent ?? 0));
    document.getElementById('host-' + key + '-ring').style.setProperty('--fill', fill + '%');
  }
}

function formatOutageDuration(seconds) {
  const minutes = Math.floor(Math.max(0, seconds) / 60);
  if (!minutes) return 'less than a minute';
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor(minutes / 60) % 24;
  return [days && days + ' d', hours && hours + ' h', minutes % 60 && minutes % 60 + ' min']
    .filter(Boolean).join(' ');
}

function renderIncidentJournal(links, incidents) {
  const journal = document.getElementById('availability-journal');
  const rows = [];
  for (const incident of incidents ?? []) {
    const name = links.get(incident.href);
    if (!name) continue;
    const entry = document.createElement('li');
    const title = document.createElement('strong');
    title.textContent = name;
    const start = new Date(incident.started_at * 1000).toLocaleString('en-GB');
    const end = incident.ended_at != null
      ? ' · recovered ' + new Date(incident.ended_at * 1000).toLocaleString('en-GB')
      : ' · ongoing';
    entry.append(title, ' · down since ' + start + end);
    rows.push(entry);
  }
  if (!rows.length) {
    const entry = document.createElement('li');
    entry.textContent = incidents === null ? 'Outage log temporarily unavailable' : 'No outages recorded in the last 24 hours';
    rows.push(entry);
  }
  if (journal.textContent !== rows.map(item => item.textContent).join('')) journal.replaceChildren(...rows);
}

function updateAvailabilitySummary(links, checks) {
  const summary = document.getElementById('availability-summary');
  const outages = document.getElementById('availability-outages');
  const now = Date.now() / 1000;
  const fresh = [...links].filter(([href]) => checks?.[href] && now - checks[href].updated_at <= 120);
  const unavailable = fresh.filter(([href]) => !checks[href].available);
  const retrying = fresh.filter(([href]) => checks[href].available && checks[href].failure).length;
  const available = fresh.length - unavailable.length - retrying;
  const unknown = links.size - fresh.length;
  const text = fresh.length
    ? 'Available ' + available + ' of ' + links.size + (retrying ? ' · Retrying — ' + retrying : '') +
      (unknown ? ' · No recent data — ' + unknown : '')
    : 'No recent availability data';
  summary.closest('.availability-overview').classList.toggle('stale', !fresh.length);
  if (summary.textContent !== text) summary.textContent = text;
  outages.hidden = !unavailable.length;
  const rows = unavailable.map(([href, name]) => {
    const item = document.createElement('li');
    const since = checks[href].unavailable_since;
    item.textContent = since
      ? name + ' unavailable for ' + formatOutageDuration(now - since)
      : name + ' unavailable';
    if (since) item.title = 'First failed check: ' + new Date(since * 1000).toLocaleString('en-GB');
    return item;
  });
  if (outages.textContent !== rows.map(item => item.textContent).join('')) outages.replaceChildren(...rows);
}

let servicesBusy = false;
let lastContainers, lastContainerUpdate, lastChecks;
let serviceLinks = new Map();
function showServiceFreshness(status, stale) {
  status.hidden = !stale;
  status.textContent = lastContainerUpdate
    ? 'Stale container data · ' + formatSampleTime(lastContainerUpdate) : 'Container metrics unavailable';
  document.querySelectorAll('.service-section').forEach(section => section.classList.toggle('data-stale', stale));
}
function renderServiceGroups(groups) {
  const widgets = servicesPage.querySelector('.dashboard-widgets');
  servicesPage.style.setProperty('--service-columns', Math.min(groups.size + 1, 3));
  servicesPage.querySelectorAll('.service-section').forEach(section => section.remove());
  for (const [name, rows] of groups) {
    const section = document.createElement('section');
    section.className = 'service-section';
    section.setAttribute('aria-label', name);
    const heading = document.createElement('h2');
    heading.textContent = name;
    const list = document.createElement('ul');
    list.className = 'service-list';
    list.append(...rows);
    section.append(heading, list);
    widgets.before(section);
  }
}
async function updateServices() {
  if (servicesBusy) return;
  servicesBusy = true;
  const status = document.getElementById('services-status');
  try {
    const response = await fetch('/api/services', {signal: AbortSignal.timeout(5000)});
    if (!response.ok) throw new Error(response.status);
    const {groups, containers, bookmarks, icons, checks, incidents, container_sample, discover_containers, hidden_containers, docker_monitoring} = await response.json();
    if (containers !== null) lastContainers = containers;
    if (container_sample?.updated_at) lastContainerUpdate = container_sample.updated_at;
    if (checks !== null) lastChecks = checks;
    const availableIcons = new Set(icons);
    renderBookmarks(bookmarks, availableIcons);
    const byName = new Map((lastContainers ?? []).map(container => [container.name, container]));
    const listedContainers = new Set();
    serviceLinks = new Map();
    const rowsByGroup = new Map();
    for (const group of groups) {
      for (const [name, entries] of Object.entries(group)) {
        const rows = rowsByGroup.get(name) ?? [];
        for (const entry of entries ?? []) {
          for (const [title, service] of Object.entries(entry)) {
            if (service.href && service.siteMonitor !== false) serviceLinks.set(service.href, title);
            const container = byName.get(service.container);
            if (container) listedContainers.add(container.name);
            const missing = containers !== null && service.container && !container;
            rows.push(serviceRow(title, service, missing ? {state: 'missing', status: 'Container missing'} : container,
                                 availableIcons, lastChecks?.[service.href], checks === null, docker_monitoring));
          }
        }
        rowsByGroup.set(name, rows);
      }
    }
    if (discover_containers) {
      for (const container of lastContainers ?? []) {
        if (listedContainers.has(container.name) || hidden_containers.includes(container.name)) continue;
        const group = /[-_]agent$/.test(container.name) ? 'Infrastructure' : 'Applications';
        if (!rowsByGroup.has(group)) rowsByGroup.set(group, []);
        rowsByGroup.get(group).push(serviceRow(container.name, null, container, availableIcons));
      }
    }
    renderServiceGroups(rowsByGroup);
    updateAvailabilitySummary(serviceLinks, checks);
    renderIncidentJournal(serviceLinks, incidents);
    showServiceFreshness(status, docker_monitoring && (containers === null || !container_sample?.updated_at ||
      container_sample.stale || Date.now() / 1000 - container_sample.updated_at > 60));
  } catch {
    updateAvailabilitySummary(serviceLinks, null);
    showServiceFreshness(status, true);
    document.querySelectorAll('.service-check:not(.stale)').forEach(label => {
      label.classList.add('stale');
      if (label.dataset.checkedAt) {
        const timestamp = ' · ' + formatSampleTime(Number(label.dataset.checkedAt));
        label.textContent += timestamp;
        label.title += timestamp;
      }
    });
  } finally {
    servicesBusy = false;
  }
}

async function dashboardJSON(path) {
  const response = await fetch(path, {cache: 'no-store'});
  if (!response.ok) throw new Error('Request failed');
  return response.json();
}

const historyPeriod = document.getElementById('history-period');
let historyRequest = 0;

async function updateAvailabilityHistory() {
  const request = ++historyRequest;
  const output = document.getElementById('history-results');
  output.textContent = 'Loading…';
  try {
    const data = await dashboardJSON('/api/history/' + historyPeriod.value);
    if (request !== historyRequest) return;
    if (!data.enabled) {
      output.textContent = 'Persistent history is disabled.';
      return;
    }
    const services = new Map([...serviceLinks].map(([href, title]) => [href, {title, hours: new Map()}]));
    for (const [href, hour, checks, up, latency, count] of data.hours ?? []) {
      services.get(href)?.hours.set(hour, {checks, up, latency, count});
    }
    const incidents = new Map((data.incidents ?? []).map(([href, count, seconds]) => [href, {count, seconds}]));
    const first = Math.floor(data.start / 3600);
    const last = Math.floor(data.end / 3600);
    const list = document.createElement('ul');
    for (const [href, {title, hours}] of services) {
      const totals = {checks: 0, up: 0};
      const bars = document.createElement('div');
      bars.className = 'latency-bars';
      bars.setAttribute('role', 'img');
      for (let hour = first; hour <= last; hour++) {
        const sample = hours.get(hour);
        totals.checks += sample?.checks ?? 0;
        totals.up += sample?.up ?? 0;
        const bar = document.createElement('span');
        const latency = sample?.count ? Math.round(sample.latency / sample.count) : null;
        if (latency !== null) {
          bar.style.height = Math.max(8, Math.min(100, 100 * latency / 500)) + '%';
          bar.className = 'latency-measured';
        }
        bar.title = new Date(hour * 3600000).toLocaleString() + ' · ' +
          (latency !== null ? latency + ' ms' : sample ? 'No HTTP response' : 'No data');
        bars.append(bar);
      }
      const item = document.createElement('li');
      const outage = incidents.get(href) ?? {count: 0, seconds: 0};
      const availability = totals.checks ? (100 * totals.up / totals.checks).toFixed(2) + '%' : 'No samples';
      item.textContent = title + ' · ' + availability + ' · ' + outage.count + ' outages · ' +
        Math.round(outage.seconds / 60) + ' min · ' + hours.size + '/' + (last - first + 1) + ' h sampled';
      bars.setAttribute('aria-label', title + ' hourly HTTP latency; ' + hours.size + ' hours sampled');
      item.append(bars);
      list.append(item);
    }
    const legend = document.createElement('p');
    legend.textContent = 'Availability is based on recorded checks. Blue bars show average hourly HTTP latency (scale: 0–500 ms).';
    output.replaceChildren(...(list.childElementCount ? [legend, list] : ['No monitored services yet.']));
  } catch {
    if (request === historyRequest) output.textContent = 'History unavailable.';
  }
}

const historySection = document.getElementById('service-history');
historySection.addEventListener('toggle', () => {
  if (historySection.open) updateAvailabilityHistory();
});
historyPeriod.addEventListener('change', updateAvailabilityHistory);

async function updateDiagnostics() {
  const output = document.getElementById('diagnostics-results');
  const refresh = document.getElementById('diagnostics-refresh');
  refresh.disabled = true;
  try {
    const data = await dashboardJSON('/api/diagnostics');
    const list = document.createElement('dl');
    const rows = [
      ['Configuration', data.configuration], ['SQLite', data.storage],
      ['Docker metrics', data.docker], ['Custom icons', data.custom_icons],
    ];
    for (const [href, probe] of Object.entries(data.probes)) {
      const result = probe.failure || (probe.status ? 'HTTP ' + probe.status : 'Waiting for check');
      rows.push([href, (probe.stale ? 'Stale · ' : '') + result]);
    }
    for (const [name, value] of rows) {
      const term = document.createElement('dt');
      term.textContent = name;
      const detail = document.createElement('dd');
      detail.textContent = value;
      list.append(term, detail);
    }
    output.replaceChildren(list);
  } catch {
    output.textContent = 'Diagnostics unavailable.';
  } finally {
    refresh.disabled = false;
  }
}
document.getElementById('diagnostics-refresh').addEventListener('click', updateDiagnostics);
document.getElementById('open-diagnostics').addEventListener('click', () => {
  document.getElementById('diagnostics-dialog').showModal();
  updateDiagnostics();
});

const nav = document.querySelector('.dashboard-nav');
const servicesPage = document.getElementById('services-page');
const hardwarePage = document.querySelector('.main-grid');
let pageTimers = [];
let pinsRendered = false;

function showPage() {
  const sensors = location.pathname === '/sensors' || location.pathname === '/sensors/';
  servicesPage.hidden = sensors;
  hardwarePage.hidden = !sensors;
  document.getElementById('connection-status').hidden = !sensors;
  for (const link of nav.querySelectorAll('a')) {
    if (link.pathname === (sensors ? '/sensors' : '/')) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  pageTimers.forEach(timer => clearInterval(timer));
  if (sensors) {
    if (!pinsRendered) {
      renderPinout();
      pinsRendered = true;
    }
    updateStatus();
    pageTimers = [setInterval(updateStatus, 800)];
  } else {
    updateServices();
    pageTimers = [setInterval(updateServices, 15000)];
    if (servicesPage.dataset.hostMonitoring === '1') {
      updateHostResources();
      pageTimers.push(setInterval(updateHostResources, 15000));
    }
  }
}

nav.addEventListener('click', event => {
  const link = event.target.closest('a');
  if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (link.pathname === location.pathname) return;
  history.pushState(null, '', link.href);
  showPage();
  window.scrollTo(0, 0);
});
window.addEventListener('popstate', showPage);
showPage();
