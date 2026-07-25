// ir_sender.js — the Home Sensors page. No libraries.
// The device cards built here must match the ones in index.html, which is what
// the browser shows before this script takes over.

(function () {
  "use strict";

  var BASE = "/apps/ir_sender";

  var grid = document.getElementById("device-grid");
  var scanBtn = document.getElementById("scan-btn");
  var alertSlot = document.getElementById("alert-slot");
  var modalBackdrop = document.getElementById("modal-backdrop");
  var modalTitle = document.getElementById("modal-title");
  var modalBody = document.getElementById("modal-body");
  var modalCloseBtn = document.getElementById("modal-close-btn");

  var openEspId = null;      // esp_id currently shown in the modal, or null
  var latestDevices = {};    // esp_id -> device view, kept fresh from WS pushes

  // ── alerts ─────────────────────────────────────────────────────────────────
  function showAlert(message, kind) {
    var el = document.createElement("div");
    el.className = "alert " + (kind === "error" ? "alert-error" : kind === "ok" ? "alert-ok" : "alert-info");
    el.textContent = message;
    // Put the message inside the popup when one is open, otherwise it would
    // be hidden behind it.
    var slot = (openEspId !== null && modalBody) ? modalBody : alertSlot;
    var prev = slot.querySelector(".alert");
    if (prev) prev.remove();
    slot.insertBefore(el, slot.firstChild);
    setTimeout(function () {
      el.style.transition = "opacity .4s";
      el.style.opacity = "0";
      setTimeout(function () { el.remove(); }, 400);
    }, 5000);
  }

  // ── fetch helpers ─────────────────────────────────────────────────────────
  function api(path, opts) {
    return fetch(BASE + path, opts || {}).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (body) {
        if (!res.ok) {
          var msg = (body && body.detail) ? body.detail : ("request failed (" + res.status + ")");
          var err = new Error(msg);
          err.body = body;
          err.status = res.status;
          throw err;
        }
        return body;
      });
    });
  }

  function postJSON(path, data) {
    return api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data || {}),
    });
  }

  // ── climate readout ────────────────────────────────────────────────────────
  // Only called for devices that have a sensor.
  function buildClimateBlock(climate) {
    var wrap = document.createElement("div");
    wrap.className = "climate" + (climate.stale ? " climate-stale" : "");

    var value = document.createElement("span");
    value.className = "climate-value";
    value.textContent = climate.display;
    wrap.appendChild(value);

    if (climate.age_display) {
      var age = document.createElement("span");
      age.className = "climate-age";
      age.textContent = climate.age_display;
      wrap.appendChild(age);
    }

    // The device is fine but the sensor is not, and the status dot stays
    // green, so say so.
    if (!climate.ok && climate.status_name) {
      var warn = document.createElement("span");
      warn.className = "climate-warn";
      warn.textContent = "Sensor: " + climate.status_name;
      wrap.appendChild(warn);
    }
    return wrap;
  }

  // ── device grid rendering ───────────────────────────────────────────────────
  function renderGrid(devices) {
    latestDevices = {};
    devices.forEach(function (d) { latestDevices[d.esp_id] = d; });

    if (!devices.length) {
      grid.innerHTML = '<div class="empty">No devices yet &mdash; press Scan now and power on a node.</div>';
      return;
    }

    grid.innerHTML = "";
    devices.forEach(function (d) {
      var box = document.createElement("div");
      box.className = "panel device-box";
      box.dataset.espId = d.esp_id;

      var row = document.createElement("div");
      row.className = "row";

      var dot = document.createElement("span");
      dot.className = "dot " + (d.online ? "dot-online" : "dot-offline");

      var name = document.createElement("strong");
      name.className = "device-name";
      name.title = "Click to rename";
      name.textContent = d.name;
      name.addEventListener("click", function (e) {
        e.stopPropagation();
        renameDevice(d.esp_id, d.name);
      });

      var spacer = document.createElement("span");
      spacer.className = "spacer";

      var idSpan = document.createElement("span");
      idSpan.className = "mono muted";
      idSpan.textContent = d.esp_id_hex;

      row.appendChild(dot);
      row.appendChild(name);
      row.appendChild(spacer);
      row.appendChild(idSpan);

      var typeLine = document.createElement("div");
      typeLine.className = "muted device-type";
      typeLine.style.marginTop = "8px";
      typeLine.title = "Device type " + (d.device_type_hex || "");
      typeLine.textContent = (d.device_type_icon || "") + " " + (d.device_type_name || "Unknown device");

      var ipLine = document.createElement("div");
      ipLine.className = "muted";
      ipLine.style.marginTop = "6px";
      // Set as text, not HTML: the address comes off the network.
      var ipValue = document.createElement("span");
      ipValue.className = "mono";
      ipValue.textContent = d.ip || "unknown";
      ipLine.appendChild(document.createTextNode("IP: "));
      ipLine.appendChild(ipValue);

      var rtLine = document.createElement("div");
      rtLine.className = "muted";
      rtLine.textContent = "Runtime: " + d.runtime_display;

      var openRow = document.createElement("div");
      openRow.className = "row";
      openRow.style.marginTop = "14px";

      var openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-sm btn-ghost";
      openBtn.textContent = "Open";

      var renameBtn = document.createElement("button");
      renameBtn.type = "button";
      renameBtn.className = "btn btn-sm btn-ghost";
      renameBtn.textContent = "Rename";
      renameBtn.addEventListener("click", function (e) {
        e.stopPropagation();          // don't open the modal too
        renameDevice(d.esp_id, d.name);
      });

      openRow.appendChild(openBtn);
      openRow.appendChild(renameBtn);

      box.appendChild(row);
      box.appendChild(typeLine);
      box.appendChild(ipLine);
      box.appendChild(rtLine);
      if (d.climate) box.appendChild(buildClimateBlock(d.climate));
      box.appendChild(openRow);

      box.addEventListener("click", function () { openModal(d.esp_id); });

      grid.appendChild(box);
    });
  }

  function refreshDevices() {
    api("/api/devices").then(renderGrid).catch(function (e) {
      showAlert("Failed to load devices: " + e.message, "error");
    });
  }

  // ── WebSocket live updates ───────────────────────────────────────────────────
  function connectWS() {
    var proto = location.protocol === "https:" ? "wss:" : "ws:";
    var url = proto + "//" + location.host + BASE + "/ws";
    var ws;
    try {
      ws = new WebSocket(url);
    } catch (e) {
      return;
    }
    ws.onmessage = function (evt) {
      try {
        var msg = JSON.parse(evt.data);
        if (msg.type === "devices") {
          renderGrid(msg.devices);
        }
      } catch (e) { /* ignore malformed frames */ }
    };
    ws.onclose = function () {
      // Try again shortly. Also covers the server not being up yet.
      setTimeout(connectWS, 3000);
    };
    ws.onerror = function () {
      ws.close();
    };
  }

  // ── rename ─────────────────────────────────────────────────────────────────
  function renameDevice(espId, currentName) {
    var name = window.prompt("Name this device (e.g. Living Room, Kitchen)", currentName);
    if (name === null) return;
    name = name.trim();
    if (!name || name === currentName) return;
    postJSON("/api/devices/" + espId + "/rename", { name: name })
      .then(function () {
        showAlert("Renamed to “" + name + "”.", "ok");
        refreshDevices();
      })
      .catch(function (e) { showAlert("Rename failed: " + e.message, "error"); });
  }

  // ── scan now ───────────────────────────────────────────────────────────────
  if (scanBtn) {
    scanBtn.addEventListener("click", function () {
      scanBtn.disabled = true;
      postJSON("/api/scan", {})
        .then(function () { showAlert("Scan broadcast sent.", "ok"); })
        .catch(function (e) { showAlert("Scan failed: " + e.message, "error"); })
        .then(function () { scanBtn.disabled = false; });
    });
  }

  // ── modal ─────────────────────────────────────────────────────────────────
  function openModal(espId) {
    openEspId = espId;
    var d = latestDevices[espId] || {};
    modalTitle.textContent = (d.name || "Device") + " (" + (d.esp_id_hex || "") + ")";
    modalBody.innerHTML = '<p class="muted">Loading&hellip;</p>';
    modalBackdrop.classList.remove("hidden");
    loadDefinition(espId);
  }

  function closeModal() {
    openEspId = null;
    modalBackdrop.classList.add("hidden");
    modalBody.innerHTML = "";
  }

  modalCloseBtn.addEventListener("click", closeModal);
  modalBackdrop.addEventListener("click", function (e) {
    if (e.target === modalBackdrop) closeModal();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && openEspId !== null) closeModal();
  });

  function loadDefinition(espId) {
    api("/api/devices/" + espId + "/definition")
      .then(function (data) { renderModalBody(espId, data); })
      .catch(function (e) {
        if (e.status === 404) {
          renderUploadOnly(espId);
        } else {
          modalBody.innerHTML = "";
          var p = document.createElement("p");
          p.className = "muted";
          p.textContent = "Failed to load definition: " + e.message;
          modalBody.appendChild(p);
        }
      });
  }

  // Device type and current reading, shown at the top of the popup.
  function buildDeviceSummary(espId) {
    var d = latestDevices[espId] || {};
    var wrap = document.createElement("div");

    var typeLine = document.createElement("div");
    typeLine.className = "muted";
    typeLine.textContent = (d.device_type_icon || "") + " " + (d.device_type_name || "Unknown device")
      + " · " + (d.device_type_hex || "");
    wrap.appendChild(typeLine);

    if (d.climate) wrap.appendChild(buildClimateBlock(d.climate));
    return wrap;
  }

  function renderUploadOnly(espId) {
    modalBody.innerHTML = "";
    modalBody.appendChild(buildDeviceSummary(espId));
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No definition uploaded yet for this device.";
    modalBody.appendChild(p);
    modalBody.appendChild(buildUploadSection(espId));
  }

  function buildUploadSection(espId) {
    var wrap = document.createElement("div");
    wrap.className = "field";

    var label = document.createElement("label");
    label.textContent = "IR definition JSON";
    wrap.appendChild(label);

    var row = document.createElement("div");
    row.className = "row";

    var input = document.createElement("input");
    input.type = "file";
    input.accept = "application/json,.json";

    var uploadBtn = document.createElement("button");
    uploadBtn.type = "button";
    uploadBtn.className = "btn btn-primary btn-sm";
    uploadBtn.textContent = "Upload";
    uploadBtn.addEventListener("click", function () {
      var file = input.files && input.files[0];
      if (!file) {
        showAlert("Choose a JSON file first.", "error");
        return;
      }
      uploadDefinition(espId, file);
    });

    row.appendChild(input);
    row.appendChild(uploadBtn);
    wrap.appendChild(row);
    return wrap;
  }

  function uploadDefinition(espId, file) {
    file.text().then(function (text) {
      return fetch(BASE + "/api/devices/" + espId + "/definition", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: text,
      });
    }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) throw new Error(body.detail || "upload failed");
        return body;
      });
    }).then(function (body) {
      showAlert("Definition loaded: " + (body.commands || []).length + " commands.", "ok");
      loadDefinition(espId);
    }).catch(function (e) {
      showAlert("Upload failed: " + e.message, "error");
    });
  }

  function renderModalBody(espId, data) {
    modalBody.innerHTML = "";

    modalBody.appendChild(buildDeviceSummary(espId));
    modalBody.appendChild(buildUploadSection(espId));

    if (data.last_sent) {
      var lastP = document.createElement("p");
      lastP.className = "muted mono";
      lastP.style.fontSize = ".8rem";
      lastP.textContent = "Last sent: " + data.last_sent.frequency + " Hz, " + data.last_sent.raw.length + " durations";
      modalBody.appendChild(lastP);
    }

    // Plus/minus controls, if the file describes adjustable settings.
    if (data.structure && data.structure.fields && data.structure.fields.length) {
      data.structure.fields.forEach(function (f) {
        modalBody.appendChild(buildStepper(espId, f));
      });
    }

    // One button per command.
    if (data.commands && data.commands.length) {
      var cmdWrap = document.createElement("div");
      cmdWrap.className = "row";
      cmdWrap.style.marginTop = "6px";
      data.commands.forEach(function (name) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn";
        btn.textContent = name;
        btn.addEventListener("click", function () { sendCommand(espId, name, btn); });
        cmdWrap.appendChild(btn);
      });
      modalBody.appendChild(cmdWrap);
    } else {
      var none = document.createElement("p");
      none.className = "muted";
      none.textContent = "No commands found in the uploaded definition.";
      modalBody.appendChild(none);
    }
  }

  function buildStepper(espId, field) {
    var wrap = document.createElement("div");
    wrap.className = "field";

    var label = document.createElement("label");
    label.textContent = field.name + (field.range ? " (" + field.range[0] + "-" + field.range[1] + ")" : "");
    wrap.appendChild(label);

    var stepper = document.createElement("div");
    stepper.className = "stepper";

    var minus = document.createElement("button");
    minus.type = "button";
    minus.textContent = "−";

    var valueSpan = document.createElement("span");
    valueSpan.className = "value";
    var current = (typeof field.current === "number") ? field.current : null;
    valueSpan.textContent = current === null ? "?" : current;

    var plus = document.createElement("button");
    plus.type = "button";
    plus.textContent = "+";

    function step(delta) {
      if (current === null) {
        showAlert("Current value unknown for '" + field.name + "' — send a command first.", "error");
        return;
      }
      var next = current + delta;
      if (field.range && (next < field.range[0] || next > field.range[1])) return;
      sendField(espId, field.name, next, valueSpan, function (applied) {
        current = applied;
      });
    }

    minus.addEventListener("click", function () { step(-1); });
    plus.addEventListener("click", function () { step(1); });

    stepper.appendChild(minus);
    stepper.appendChild(valueSpan);
    stepper.appendChild(plus);
    wrap.appendChild(stepper);
    return wrap;
  }

  function sendCommand(espId, name, btn) {
    if (btn) btn.disabled = true;
    postJSON("/api/devices/" + espId + "/send", { command: name })
      .then(function (result) {
        showAlert(name + ": " + (result.status_name || result.error || (result.ok ? "OK" : "failed")),
          result.ok ? "ok" : "error");
        refreshDevices();
      })
      .catch(function (e) { showAlert("Send failed: " + e.message, "error"); })
      .then(function () { if (btn) btn.disabled = false; });
  }

  function sendField(espId, fieldName, value, valueSpan, onApplied) {
    postJSON("/api/devices/" + espId + "/field", { field: fieldName, value: value })
      .then(function (result) {
        if (result.ok) {
          valueSpan.textContent = value;
          onApplied(value);
        }
        showAlert(fieldName + " -> " + value + ": " + (result.status_name || result.error || (result.ok ? "OK" : "failed")),
          result.ok ? "ok" : "error");
      })
      .catch(function (e) {
        // Includes files that have no adjustable settings.
        showAlert("Field update failed: " + e.message, "error");
      });
  }

  // ── boot ─────────────────────────────────────────────────────────────────
  // Redraw the cards so their buttons work, then keep them updating live.
  refreshDevices();
  connectWS();
})();
