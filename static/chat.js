(function () {
  const SESSION_KEY = "tiffinly_support_session_id";
  let sessionId = sessionStorage.getItem(SESSION_KEY);
  if (!sessionId) {
    sessionId = "web-" + Math.random().toString(36).slice(2, 10);
    sessionStorage.setItem(SESSION_KEY, sessionId);
  }

  const chatLog = document.getElementById("chatLog");
  const emptyState = document.getElementById("emptyState");
  const chatForm = document.getElementById("chatForm");
  const messageInput = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");
  const talkToPersonBtn = document.getElementById("talkToPersonBtn");
  const errorBanner = document.getElementById("errorBanner");
  const sessionLabel = document.getElementById("sessionLabel");

  sessionLabel.textContent = "Session " + sessionId;

  let isBusy = false;
  let pendingNode = null;

  function formatTime() {
    const now = new Date();
    return now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function showError(msg) {
    errorBanner.textContent = msg;
    errorBanner.hidden = false;
  }

  function clearError() {
    errorBanner.textContent = "";
    errorBanner.hidden = true;
  }

  function setBusy(busy) {
    isBusy = busy;
    sendBtn.disabled = busy;
    talkToPersonBtn.disabled = busy;
  }

  function removeEmptyState() {
    if (emptyState && emptyState.parentNode === chatLog) {
      emptyState.remove();
    }
  }

  function appendCustomerTurn(text) {
    removeEmptyState();
    const article = document.createElement("article");
    article.className = "slip-entry slip-entry--animate";

    const head = document.createElement("div");
    head.className = "entry-head";

    const role = document.createElement("span");
    role.className = "entry-role";
    role.textContent = "Customer";

    const time = document.createElement("span");
    time.className = "entry-time";
    time.textContent = formatTime();

    head.append(role, time);

    const body = document.createElement("p");
    body.className = "entry-body";
    body.textContent = text;

    article.append(head, body);
    chatLog.appendChild(article);
    article.scrollIntoView({ block: "end" });
  }

  function showPending(label) {
    clearPending();
    pendingNode = document.createElement("div");
    pendingNode.className = "slip-pending";
    pendingNode.textContent = label;
    chatLog.appendChild(pendingNode);
    pendingNode.scrollIntoView({ block: "end" });
  }

  function clearPending() {
    if (pendingNode && pendingNode.parentNode === chatLog) {
      pendingNode.remove();
    }
    pendingNode = null;
  }

  function appendBotResponse(data) {
    removeEmptyState();
    const article = document.createElement("article");
    article.className = "slip-entry slip-entry--bot slip-entry--animate";
    if (data.status === "refused") {
      article.classList.add("slip-entry--refused");
    }

    const head = document.createElement("div");
    head.className = "entry-head";

    const left = document.createElement("span");
    const role = document.createElement("span");
    role.className = "entry-role";
    role.textContent = "Support reply";

    const tag = document.createElement("span");
    tag.className = "state-tag";
    if (data.status === "answered") {
      tag.classList.add("state-tag--answered");
      tag.textContent = "Answered";
    } else if (data.status === "refused") {
      tag.classList.add("state-tag--refused");
      tag.textContent = data.refusal_reason === "off_topic" ? "Out of scope" : "Blocked";
    } else {
      tag.classList.add("state-tag--handoff");
      tag.textContent = "Passed to a person";
    }
    left.append(role, tag);

    const metaTime = document.createElement("span");
    metaTime.className = "entry-time";
    metaTime.textContent = data.latency_ms ? formatTime() + "  " + data.latency_ms + " ms" : formatTime();

    head.append(left, metaTime);
    article.appendChild(head);

    if (data.status === "handoff" && data.handoff) {
      const intro = document.createElement("p");
      intro.className = "entry-body";
      intro.textContent = "A support specialist will reply within 2 hours.";
      article.appendChild(intro);

      const stub = document.createElement("div");
      stub.className = "handoff-stub";

      const row = document.createElement("div");
      row.className = "handoff-ticket-row";
      const ticket = document.createElement("span");
      ticket.textContent = "Ticket " + data.handoff.ticket_id;
      const statusTxt = document.createElement("span");
      statusTxt.textContent = "Queued for human review";
      row.append(ticket, statusTxt);

      const summary = document.createElement("p");
      summary.className = "handoff-summary";
      summary.textContent = data.handoff.summary;

      stub.append(row, summary);
      article.appendChild(stub);
    } else {
      const body = document.createElement("p");
      body.className = "entry-body";
      body.textContent = data.answer;
      article.appendChild(body);
    }

    if (data.status === "answered" && Array.isArray(data.sources) && data.sources.length > 0) {
      const stub = document.createElement("div");
      stub.className = "source-stub";

      const label = document.createElement("p");
      label.className = "source-stub-label";
      label.textContent = data.sources.length === 1 ? "Source article" : "Source articles";
      stub.appendChild(label);

      const list = document.createElement("ul");
      list.className = "source-list";
      data.sources.forEach(function (src) {
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.href = src.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = src.title;

        const urlSpan = document.createElement("span");
        urlSpan.className = "source-url";
        urlSpan.textContent = src.url;

        li.append(link, urlSpan);
        list.appendChild(li);
      });
      stub.appendChild(list);
      article.appendChild(stub);
    }

    chatLog.appendChild(article);
    article.scrollIntoView({ block: "end" });
  }

  async function sendMessage(text) {
    const trimmed = text.trim();
    if (!trimmed || isBusy) {
      return;
    }
    clearError();
    appendCustomerTurn(trimmed);
    messageInput.value = "";
    setBusy(true);
    showPending("Checking Tiffinly help articles...");

    try {
      const res = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, message: trimmed }),
      });
      clearPending();
      if (res.status === 429) {
        showError("Too many messages in one minute. Wait a moment before sending another message.");
        return;
      }
      if (!res.ok) {
        showError("The support server returned an error (" + res.status + "). Wait a moment and send your message again.");
        return;
      }
      const data = await res.json();
      appendBotResponse(data);
    } catch (_err) {
      clearPending();
      showError("Couldn't reach the server. Check your connection and send it again.");
    } finally {
      setBusy(false);
      messageInput.focus();
    }
  }

  async function requestHumanHandoff() {
    if (isBusy) {
      return;
    }
    clearError();
    setBusy(true);
    showPending("Creating a handoff ticket for a support specialist...");

    try {
      const res = await fetch("/handoff", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, reason: "user_clicked_talk_to_person" }),
      });
      clearPending();
      if (!res.ok) {
        showError("Could not create a handoff ticket right now. Wait a moment and click Talk to a person again.");
        return;
      }
      const data = await res.json();
      appendBotResponse(data);
    } catch (_err) {
      clearPending();
      showError("Couldn't reach the server. Check your connection and click Talk to a person again.");
    } finally {
      setBusy(false);
    }
  }

  chatForm.addEventListener("submit", function (event) {
    event.preventDefault();
    sendMessage(messageInput.value);
  });

  messageInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage(messageInput.value);
    }
  });

  talkToPersonBtn.addEventListener("click", requestHumanHandoff);

  document.querySelectorAll(".topic-chip").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const prompt = btn.getAttribute("data-prompt") || "";
      sendMessage(prompt);
    });
  });
})();
