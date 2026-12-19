(function () {
  const lockGate = document.getElementById("adminLockGate");
  const lockStage = document.getElementById("lockStage");
  const lockStatusText = document.getElementById("lockStatusText");
  const showcasePinHint = document.getElementById("showcasePinHint");
  const showcasePinValue = document.getElementById("showcasePinValue");
  const pinForm = document.getElementById("pinForm");
  const pinInputs = Array.from(document.querySelectorAll(".pin-digit"));
  const showPinToggle = document.getElementById("showPinToggle");
  const unlockBtn = document.getElementById("unlockBtn");
  const pinError = document.getElementById("pinError");

  const adminPanel = document.getElementById("adminPanel");
  const adminError = document.getElementById("adminError");
  const adminNotice = document.getElementById("adminNotice");
  const refreshBtn = document.getElementById("refreshBtn");
  const resetStatsBtn = document.getElementById("resetStatsBtn");
  const resetConfirmBar = document.getElementById("resetConfirmBar");
  const confirmResetBtn = document.getElementById("confirmResetBtn");
  const cancelResetBtn = document.getElementById("cancelResetBtn");
  const lockBtn = document.getElementById("lockBtn");
  const toggleDetailsBtn = document.getElementById("toggleDetailsBtn");
  const extraAdminDetails = document.getElementById("extraAdminDetails");

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let isAuthenticating = false;

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, prefersReducedMotion ? 0 : ms);
    });
  }

  function getPinValue() {
    return pinInputs
      .map(function (el) {
        return el.value;
      })
      .join("");
  }

  function updateKeyAlignment() {
    const filled = pinInputs.filter(function (el) {
      return /^\d$/.test(el.value);
    }).length;
    lockStage.style.setProperty("--key-nudge", String(-(filled * 3)) + "px");
  }

  function clearPinBoxes(focusFirst) {
    pinInputs.forEach(function (el) {
      el.value = "";
    });
    updateKeyAlignment();
    if (focusFirst && pinInputs[0]) {
      pinInputs[0].focus();
    }
  }

  function setLockState(state, message) {
    lockStage.setAttribute("data-state", state);
    if (message) {
      lockStatusText.textContent = message;
    }
  }

  function showPinError(msg) {
    pinError.textContent = msg;
    pinError.hidden = false;
  }

  function clearPinError() {
    pinError.textContent = "";
    pinError.hidden = true;
  }

  function showUnlockedDashboard() {
    lockGate.hidden = true;
    adminPanel.hidden = false;
    refreshBtn.hidden = false;
    resetStatsBtn.hidden = false;
    lockBtn.hidden = false;
    resetConfirmBar.hidden = true;
    adminNotice.hidden = true;
  }

  function showLockedGate(focusFirst) {
    adminPanel.hidden = true;
    refreshBtn.hidden = true;
    resetStatsBtn.hidden = true;
    lockBtn.hidden = true;
    resetConfirmBar.hidden = true;
    adminNotice.hidden = true;
    lockGate.hidden = false;
    setLockState("locked", "Ledger locked. Enter the 6-digit dispatch passcode to insert the key.");
    clearPinError();
    clearPinBoxes(focusFirst);
  }

  function showNotice(msg) {
    adminNotice.textContent = msg;
    adminNotice.hidden = false;
  }

  async function loadStats(showUpdatedNotice) {
    adminError.hidden = true;
    refreshBtn.disabled = true;
    try {
      const [statsRes, handoffsRes, eventsRes] = await Promise.all([
        fetch("/admin/stats", { credentials: "same-origin", cache: "no-store" }),
        fetch("/admin/handoffs", { credentials: "same-origin", cache: "no-store" }),
        fetch("/admin/events", { credentials: "same-origin", cache: "no-store" }),
      ]);
      if (statsRes.status === 401 || handoffsRes.status === 401 || eventsRes.status === 401) {
        showLockedGate(true);
        return;
      }
      if (!statsRes.ok || !handoffsRes.ok || !eventsRes.ok) {
        throw new Error("HTTP error");
      }
      const stats = await statsRes.json();
      const handoffs = await handoffsRes.json();
      const events = await eventsRes.json();

      document.getElementById("totalChats").textContent = String(stats.total_chats);
      document.getElementById("answeredCount").textContent = String(stats.answered_count);
      document.getElementById("refusedCount").textContent = String(stats.refused_count);
      document.getElementById("handoffSummary").textContent =
        stats.handoff_count + " (" + (stats.handoff_rate * 100).toFixed(1) + "%)";
      document.getElementById("unsafeBlocked").textContent = String(stats.unsafe_outputs_blocked);
      document.getElementById("injectionsBlocked").textContent = String(stats.injections_blocked);
      document.getElementById("llmErrors").textContent = stats.llm_errors + " / " + stats.fallback_used;
      document.getElementById("avgLatency").textContent = stats.avg_latency_ms + " ms";
      document.getElementById("cacheHitRate").textContent = (stats.cache_hit_rate * 100).toFixed(1) + "%";

      const list = document.getElementById("handoffList");
      list.innerHTML = "";
      if (!handoffs.length) {
        const p = document.createElement("p");
        p.textContent = "No handoff tickets recorded yet.";
        list.appendChild(p);
      } else {
        handoffs.forEach(function (h) {
          const item = document.createElement("article");
          item.className = "handoff-log-item";

          const row = document.createElement("div");
          row.className = "handoff-ticket-row";
          const idSpan = document.createElement("span");
          idSpan.textContent = "Ticket " + h.id + " (" + h.reason + ")";
          const tsSpan = document.createElement("span");
          tsSpan.textContent = new Date(h.ts).toLocaleString();
          row.append(idSpan, tsSpan);

          const sum = document.createElement("p");
          sum.className = "handoff-summary";
          sum.textContent = h.summary;

          item.append(row, sum);

          const extra = document.createElement("div");
          extra.className = "admin-transcript";
          extra.hidden = true;
          const sessionLine = document.createElement("p");
          sessionLine.className = "handoff-session-meta";
          sessionLine.textContent = "Session " + h.session_id;
          extra.appendChild(sessionLine);
          if (h.transcript_masked) {
            const transcript = document.createElement("p");
            transcript.className = "handoff-summary";
            transcript.textContent = "Masked transcript:\n" + h.transcript_masked;
            extra.appendChild(transcript);
          }

          const cardBtn = document.createElement("button");
          cardBtn.type = "button";
          cardBtn.className = "btn-learn-more btn-learn-more--inline";
          cardBtn.setAttribute("aria-expanded", "false");
          cardBtn.textContent = "Learn more";
          cardBtn.addEventListener("click", function () {
            const opening = extra.hidden;
            extra.hidden = !opening;
            cardBtn.setAttribute("aria-expanded", opening ? "true" : "false");
            cardBtn.textContent = opening ? "Show less" : "Learn more";
          });

          item.append(cardBtn, extra);
          list.appendChild(item);
        });
      }

      const eventList = document.getElementById("eventList");
      eventList.innerHTML = "";
      if (!events.length) {
        const p = document.createElement("p");
        p.textContent = "No system or guardrail issues recorded.";
        eventList.appendChild(p);
      } else {
        events.forEach(function (ev) {
          const item = document.createElement("article");
          item.className = "handoff-log-item admin-event-item";

          const row = document.createElement("div");
          row.className = "handoff-ticket-row admin-event-row";
          const typeSpan = document.createElement("span");
          typeSpan.textContent = ev.type;
          const tsSpan = document.createElement("span");
          tsSpan.textContent = ev.ts;
          row.append(typeSpan, tsSpan);

          const detail = document.createElement("p");
          detail.className = "handoff-summary";
          detail.textContent = ev.detail;

          item.append(row, detail);
          eventList.appendChild(item);
        });
      }
      if (showUpdatedNotice) {
        showNotice("Metrics refreshed at " + new Date().toLocaleTimeString() + ".");
      }
    } catch (_err) {
      adminError.textContent = "Couldn't load metrics from SQLite. Check that the server is running and click Refresh metrics.";
      adminError.hidden = false;
    } finally {
      refreshBtn.disabled = false;
    }
  }

  async function submitPin() {
    if (isAuthenticating) {
      return;
    }
    const pin = getPinValue();
    if (!/^\d{6}$/.test(pin)) {
      showPinError("Enter all 6 numeric digits before inserting the key.");
      const firstEmpty = pinInputs.find(function (el) {
        return !/^\d$/.test(el.value);
      });
      if (firstEmpty) {
        firstEmpty.focus();
      }
      return;
    }

    clearPinError();
    isAuthenticating = true;
    unlockBtn.disabled = true;
    pinInputs.forEach(function (el) {
      el.disabled = true;
    });

    // Step 1: Slide the key into the padlock keyhole
    setLockState("inserting", "Inserting key into padlock...");
    const verifyPromise = fetch("/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ pin: pin }),
    });

    await sleep(340);

    try {
      const res = await verifyPromise;
      if (res.ok) {
        // Step 2a: Key turns and shackle opens
        setLockState("turning", "Key accepted. Turning cylinder...");
        await sleep(280);
        setLockState("unlocked", "Padlock opened. Loading support ledger...");
        await sleep(520);
        showUnlockedDashboard();
        await loadStats();
      } else {
        // Step 2b: Key refuses to turn, padlock shakes, key ejects
        let detail = "Incorrect 6-digit passcode. Padlock remains locked.";
        try {
          const errBody = await res.json();
          if (errBody && errBody.detail) {
            detail = errBody.detail;
          }
        } catch (_parseErr) {
          // keep default message
        }
        setLockState("rejected", "Wrong key — cylinder did not turn.");
        showPinError(detail);
        await sleep(520);
        setLockState("locked", "Ledger locked. Enter the 6-digit dispatch passcode to insert the key.");
        clearPinBoxes(true);
      }
    } catch (_err) {
      setLockState("locked", "Ledger locked. Check your server connection and try again.");
      showPinError("Couldn't reach the server to verify the passcode. Check your connection and try again.");
    } finally {
      isAuthenticating = false;
      unlockBtn.disabled = false;
      pinInputs.forEach(function (el) {
        el.disabled = false;
      });
      if (!lockGate.hidden && pinInputs[0] && getPinValue().length === 0) {
        pinInputs[0].focus();
      }
    }
  }

  pinInputs.forEach(function (input, idx) {
    input.addEventListener("input", function () {
      const digitsOnly = input.value.replace(/\D/g, "");
      if (digitsOnly.length > 1) {
        // Handle autofill or multi-char paste inside a box
        digitsOnly
          .slice(0, pinInputs.length - idx)
          .split("")
          .forEach(function (ch, offset) {
            pinInputs[idx + offset].value = ch;
          });
        const nextIdx = Math.min(pinInputs.length - 1, idx + digitsOnly.length);
        pinInputs[nextIdx].focus();
      } else {
        input.value = digitsOnly;
        if (digitsOnly && idx < pinInputs.length - 1) {
          pinInputs[idx + 1].focus();
        }
      }
      clearPinError();
      updateKeyAlignment();
      if (/^\d{6}$/.test(getPinValue())) {
        submitPin();
      }
    });

    input.addEventListener("keydown", function (event) {
      if (event.key === "Backspace") {
        if (input.value) {
          input.value = "";
          updateKeyAlignment();
        } else if (idx > 0) {
          pinInputs[idx - 1].value = "";
          pinInputs[idx - 1].focus();
          updateKeyAlignment();
        }
        event.preventDefault();
      } else if (event.key === "ArrowLeft" && idx > 0) {
        pinInputs[idx - 1].focus();
        event.preventDefault();
      } else if (event.key === "ArrowRight" && idx < pinInputs.length - 1) {
        pinInputs[idx + 1].focus();
        event.preventDefault();
      }
    });

    input.addEventListener("paste", function (event) {
      const pasted = (event.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "");
      if (!pasted) {
        return;
      }
      event.preventDefault();
      pasted
        .slice(0, pinInputs.length)
        .split("")
        .forEach(function (ch, i) {
          pinInputs[i].value = ch;
        });
      updateKeyAlignment();
      const target = Math.min(pinInputs.length - 1, pasted.length - 1);
      if (target >= 0) {
        pinInputs[target].focus();
      }
      if (/^\d{6}$/.test(getPinValue())) {
        submitPin();
      }
    });
  });

  showPinToggle.addEventListener("change", function () {
    const nextType = showPinToggle.checked ? "text" : "password";
    pinInputs.forEach(function (el) {
      el.type = nextType;
    });
  });

  pinForm.addEventListener("submit", function (event) {
    event.preventDefault();
    submitPin();
  });

  refreshBtn.addEventListener("click", function () {
    loadStats(true);
  });

  resetStatsBtn.addEventListener("click", function () {
    adminNotice.hidden = true;
    adminError.hidden = true;
    resetConfirmBar.hidden = !resetConfirmBar.hidden;
  });

  cancelResetBtn.addEventListener("click", function () {
    resetConfirmBar.hidden = true;
  });

  confirmResetBtn.addEventListener("click", async function () {
    confirmResetBtn.disabled = true;
    resetStatsBtn.disabled = true;
    adminError.hidden = true;
    try {
      const res = await fetch("/admin/reset", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
      });
      if (res.status === 401) {
        showLockedGate(true);
        return;
      }
      if (!res.ok) {
        throw new Error("Reset failed");
      }
      resetConfirmBar.hidden = true;
      await loadStats(false);
      showNotice("All SQLite support stats, handoff tickets, and events have been reset.");
    } catch (_err) {
      adminError.textContent = "Couldn't reset stats. Check that the server is running and try again.";
      adminError.hidden = false;
    } finally {
      confirmResetBtn.disabled = false;
      resetStatsBtn.disabled = false;
    }
  });

  toggleDetailsBtn.addEventListener("click", function () {
    const opening = extraAdminDetails.hidden;
    extraAdminDetails.hidden = !opening;
    toggleDetailsBtn.setAttribute("aria-expanded", opening ? "true" : "false");
    toggleDetailsBtn.textContent = opening ? "Show less" : "Learn more";
  });

  lockBtn.addEventListener("click", async function () {
    try {
      await fetch("/admin/logout", { method: "POST", credentials: "same-origin" });
    } catch (_err) {
      // ignore network error on logout and still clear client view
    }
    showLockedGate(true);
  });

  async function init() {
    try {
      const res = await fetch("/admin/session", { credentials: "same-origin", cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        if (data.demo_pin) {
          showcasePinValue.textContent = data.demo_pin;
          showcasePinHint.hidden = false;
        } else {
          showcasePinHint.hidden = true;
        }
        if (data.authenticated) {
          showUnlockedDashboard();
          await loadStats(false);
          return;
        }
      }
    } catch (_err) {
      // fall back to locked gate
    }
    showLockedGate(true);
  }

  init();
})();
