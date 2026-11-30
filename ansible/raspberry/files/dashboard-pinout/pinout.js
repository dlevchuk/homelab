function renderPinoutRows(pins, renderPin, showRow = () => true) {
  const labelContent = pin => `<span class="pin-name">${pin.name}</span>
    ${pin.sub ? `<span class="pin-sub">(${pin.sub})</span>` : ''}`;
  const tag = pin => `<span id="pin-tag-${pin.pin}"></span>`;
  let rows = '';
  for (let index = 0; index < pins.length; index += 2) {
    const left = pins[index];
    const right = pins[index + 1];
    if (!showRow(left, right)) continue;
    rows += `
      <div class="pin-row">
        <div class="pin-label left" id="pin-label-${left.pin}">
          ${labelContent(left)}${tag(left)}
        </div>
        ${renderPin(left)}${renderPin(right)}
        <div class="pin-label right" id="pin-label-${right.pin}">
          ${tag(right)}${labelContent(right)}
        </div>
      </div>`;
  }
  return rows;
}
