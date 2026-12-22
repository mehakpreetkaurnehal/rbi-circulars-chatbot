/* RBI Circulars Chat UI — frontend logic (no external dependencies). */
(function () {
  "use strict";

  const state = {
    conversations: [],
    currentConversationId: null,
    messages: [],
    models: null,
    selected: null,
    health: null,
    sending: false,
    healthTimer: null,
    toastTimer: null,
  };

  const els = {};
  const MODEL_STORAGE_KEY = "rbi_ui_model";

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /* ---------------------- Minimal safe Markdown renderer ---------------------- */
  function renderInline(raw) {
    let text = escapeHtml(raw);
    text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    text = text.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    return text;
  }

  function renderMarkdown(text) {
    if (!text) return "";
    let source = String(text).replace(/\r\n/g, "\n");
    const codeBlocks = [];
    source = source.replace(/```([A-Za-z0-9_-]*)\n([\s\S]*?)```/g, function (_m, _lang, code) {
      const idx = codeBlocks.push("<pre><code>" + escapeHtml(code.replace(/\n$/, "")) + "</code></pre>") - 1;
      return "\u0000CODE" + idx + "\u0000";
    });

    const lines = source.split("\n");
    const out = [];
    let listType = null;
    let paragraph = [];

    function flushParagraph() {
      if (paragraph.length) {
        out.push("<p>" + paragraph.map(renderInline).join("<br>") + "</p>");
        paragraph = [];
      }
    }
    function closeList() {
      if (listType) {
        out.push("</" + listType + ">");
        listType = null;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        flushParagraph();
        closeList();
        continue;
      }

      if (/^\u0000CODE\d+\u0000$/.test(trimmed)) {
        flushParagraph();
        closeList();
        out.push(trimmed);
        continue;
      }

      const heading = trimmed.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        flushParagraph();
        closeList();
        const level = Math.min(4, heading[1].length);
        out.push("<h" + level + ">" + renderInline(heading[2]) + "</h" + level + ">");
        continue;
      }

      const ul = trimmed.match(/^[-*]\s+(.*)$/);
      if (ul) {
        flushParagraph();
        if (listType !== "ul") {
          closeList();
          listType = "ul";
          out.push("<ul>");
        }
        out.push("<li>" + renderInline(ul[1]) + "</li>");
        continue;
      }

      const ol = trimmed.match(/^\d+[.)]\s+(.*)$/);
      if (ol) {
        flushParagraph();
        if (listType !== "ol") {
          closeList();
          listType = "ol";
          out.push("<ol>");
        }
        out.push("<li>" + renderInline(ol[1]) + "</li>");
        continue;
      }

      const quote = trimmed.match(/^>\s?(.*)$/);
      if (quote) {
        flushParagraph();
        closeList();
        out.push("<blockquote>" + renderInline(quote[1]) + "</blockquote>");
        continue;
      }

      closeList();
      paragraph.push(trimmed);
    }

    flushParagraph();
    closeList();

    let html = out.join("");
    html = html.replace(/\u0000CODE(\d+)\u0000/g, function (_m, idx) {
      return codeBlocks[Number(idx)] || "";
    });
    return html;
  }

  /* ------------------------------ Utilities ------------------------------ */
  function formatDate(value) {
    if (!value) return "";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return "";
    try {
      return d.toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (_e) {
      return "";
    }
  }

  function showToast(message) {
    const el = els.toast;
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      el.classList.remove("show");
    }, 4200);
  }

  async function fetchJson(url, options) {
    const res = await fetch(url, options);
    let data = null;
    try {
      data = await res.json();
    } catch (_e) {
      data = null;
    }
    if (!res.ok) {
      const msg = (data && (data.error || data.detail)) || "HTTP " + res.status;
      const err = new Error(msg);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function scrollToBottom() {
    if (!els.chatScroll) return;
    els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
  }

  function setComposerDisabled(disabled) {
    if (els.sendBtn) {
      els.sendBtn.disabled = disabled;
      const label = els.sendBtn.querySelector(".send-label");
      if (label) label.textContent = disabled ? "Working…" : "Send";
    }
    if (els.questionInput) els.questionInput.disabled = disabled;
  }

  function autoResizeInput() {
    const ta = els.questionInput;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 190) + "px";
  }

  /* ------------------------------- Status ------------------------------ */
  function setStatus(rowId, kind, text) {
    const row = $(rowId);
    if (!row) return;
    const dot = row.querySelector(".status-dot");
    const label = row.querySelector(".status-text");
    if (dot) {
      dot.className = "status-dot " + kind;
    }
    if (label) {
      label.textContent = text;
    }
  }

  async function loadHealth() {
    try {
      const data = await fetchJson("/api/health");
      state.health = data;
      if (data.db_ok) {
        setStatus("statusDb", "ok", "Database: connected (" + data.conversations + " chats)");
      } else {
        setStatus("statusDb", "bad", "Database: unavailable");
      }

      if (data.retrieval_error) {
        setStatus("statusRetrieval", "bad", "Retrieval: error");
      } else if (data.retrieval_ready) {
        setStatus("statusRetrieval", "ok", "Retrieval: ready");
      } else {
        setStatus("statusRetrieval", "warn", "Retrieval: warming models…");
      }

      if (data.local_available) {
        setStatus("statusLocal", "ok", "Ollama: ready");
      } else {
        setStatus("statusLocal", "warn", "Ollama: offline");
      }

      if (!data.retrieval_ready && !data.retrieval_error) {
        if (!state.healthTimer) {
          state.healthTimer = setInterval(function () {
            loadHealth();
          }, 3000);
        }
      } else if (state.healthTimer) {
        clearInterval(state.healthTimer);
        state.healthTimer = null;
      }
    } catch (err) {
      setStatus("statusDb", "bad", "Database: unavailable");
      setStatus("statusRetrieval", "bad", "Retrieval: unavailable");
      setStatus("statusLocal", "bad", "Ollama: unknown");
    }
  }

  /* ------------------------------- Models ------------------------------ */
  function updateModelHint() {
    const hint = els.modelHint;
    if (!hint) return;
    const data = state.models;
    const selected = state.selected;
    hint.classList.remove("warn");
    if (!data) {
      hint.textContent = "";
      return;
    }
    if (!selected) {
      hint.classList.add("warn");
      hint.textContent =
        "No answer model is available. Add GEMINI_KEYS to .env or start Ollama (`ollama serve`) and click refresh.";
      return;
    }
    if (selected.provider === "gemini") {
      if (data.gemini_available) {
        hint.textContent =
          "Gemini API ready · " +
          data.gemini_key_count +
          " key(s) configured · grounded answers with validated citations.";
      } else {
        hint.classList.add("warn");
        hint.textContent =
          "Gemini is selected but no GEMINI_KEYS are configured in .env. Choose a local Ollama model or add keys.";
      }
    } else {
      if (data.local_available) {
        hint.textContent =
          "Local model via Ollama at " +
          data.ollama_base_url +
          " · recommended: " +
          data.recommended_local +
          " · runs on your machine.";
      } else {
        hint.classList.add("warn");
        hint.textContent =
          "Ollama is not available at " +
          data.ollama_base_url +
          (data.ollama_error ? " (" + data.ollama_error + ")" : "") +
          ". Start Ollama and click refresh, or use Gemini.";
      }
    }
  }

  function saveSelectedModel(selection) {
    try {
      localStorage.setItem(MODEL_STORAGE_KEY, JSON.stringify(selection));
    } catch (_e) {
      /* ignore storage errors */
    }
  }

  async function loadModels() {
    try {
      const data = await fetchJson("/api/models");
      state.models = data;
      const select = els.modelSelect;
      select.innerHTML = "";

      const allOptions = [];

      function addGroup(label, items) {
        if (!items || !items.length) return;
        const group = document.createElement("optgroup");
        group.label = label;
        items.forEach(function (m) {
          const option = document.createElement("option");
          option.value = m.provider + "::" + m.id;
          let text = m.label || m.id;
          if (!m.available) {
            text += m.provider === "local" && !m.installed ? " — not installed" : " — unavailable";
          }
          option.textContent = text;
          option.disabled = !m.available;
          option.dataset.provider = m.provider;
          option.dataset.model = m.id;
          group.appendChild(option);
          allOptions.push(m);
        });
        select.appendChild(group);
      }

      addGroup("Gemini API", data.gemini || []);
      addGroup("Local (Ollama)", data.local || []);

      let saved = null;
      try {
        saved = JSON.parse(localStorage.getItem(MODEL_STORAGE_KEY) || "null");
      } catch (_e) {
        saved = null;
      }

      let chosen = null;
      if (saved) {
        chosen =
          allOptions.find(function (m) {
            return m.available && m.provider === saved.provider && m.id === saved.model;
          }) || null;
      }
      if (!chosen && data.default) {
        chosen =
          allOptions.find(function (m) {
            return m.available && m.provider === data.default.provider && m.id === data.default.model;
          }) || null;
      }
      if (!chosen) {
        chosen = allOptions.find(function (m) {
          return m.available;
        }) || null;
      }

      if (chosen) {
        select.value = chosen.provider + "::" + chosen.id;
        state.selected = { provider: chosen.provider, model: chosen.id };
      } else {
        state.selected = null;
      }
      updateModelHint();
      updateSendAvailability();
    } catch (err) {
      showToast("Could not load models: " + err.message);
    }
  }

  function updateSendAvailability() {
    if (!els.sendBtn || !els.questionInput) return;
    if (state.sending) return;
    const hasModel = Boolean(state.selected);
    els.sendBtn.disabled = !hasModel;
  }

  /* ---------------------------- Conversations --------------------------- */
  function renderConversationList() {
    const container = els.conversationList;
    if (!container) return;
    if (!state.conversations.length) {
      container.innerHTML = '<div class="empty-sidebar">No conversations yet. Ask a question to start.</div>';
      return;
    }
    const html = state.conversations
      .map(function (c) {
        const active = c.conversation_id === state.currentConversationId ? " active" : "";
        const providerLabel = c.last_provider === "local" ? "Local" : c.last_provider === "gemini" ? "Gemini" : "";
        const metaParts = [];
        if (providerLabel) metaParts.push(providerLabel + (c.last_model ? " · " + c.last_model : ""));
        if (c.message_count != null) metaParts.push(c.message_count + " msg");
        if (c.updated_at) metaParts.push(formatDate(c.updated_at));
        const meta = metaParts.join(" · ");
        return (
          '<div class="conv-item' +
          active +
          '" data-id="' +
          escapeHtml(c.conversation_id) +
          '" role="button" tabindex="0">' +
          '<div class="conv-main">' +
          '<div class="conv-title">' +
          escapeHtml(c.title || "Untitled chat") +
          "</div>" +
          '<div class="conv-meta">' +
          escapeHtml(meta) +
          "</div>" +
          "</div>" +
          '<button class="conv-delete" type="button" title="Delete chat" data-delete-id="' +
          escapeHtml(c.conversation_id) +
          '">✕</button>' +
          "</div>"
        );
      })
      .join("");
    container.innerHTML = html;
  }

  async function loadConversations() {
    try {
      const data = await fetchJson("/api/conversations");
      state.conversations = data.conversations || [];
      renderConversationList();
    } catch (err) {
      els.conversationList.innerHTML =
        '<div class="empty-sidebar">Could not load chats: ' + escapeHtml(err.message) + "</div>";
    }
  }

  function closeMobileSidebar() {
    if (els.sidebar) els.sidebar.classList.remove("open");
    if (els.sidebarBackdrop) els.sidebarBackdrop.classList.remove("open");
  }

  function openMobileSidebar() {
    if (els.sidebar) els.sidebar.classList.add("open");
    if (els.sidebarBackdrop) els.sidebarBackdrop.classList.add("open");
  }

  function setTitle(title) {
    if (els.chatTitle) els.chatTitle.textContent = title || "New chat";
  }

  function newChat() {
    state.currentConversationId = null;
    state.messages = [];
    setTitle("New chat");
    renderMessages();
    closeMobileSidebar();
    renderConversationList();
    if (els.questionInput) els.questionInput.focus();
  }

  async function openConversation(conversationId) {
    try {
      const data = await fetchJson("/api/conversations/" + encodeURIComponent(conversationId));
      state.currentConversationId = data.conversation.conversation_id;
      state.messages = data.messages || [];
      setTitle(data.conversation.title || "Chat");
      renderMessages();
      renderConversationList();
      closeMobileSidebar();
      scrollToBottom();
    } catch (err) {
      showToast("Could not open conversation: " + err.message);
    }
  }

  async function deleteConversation(conversationId) {
    if (!window.confirm("Delete this conversation and its messages?")) return;
    try {
      await fetchJson("/api/conversations/" + encodeURIComponent(conversationId), {
        method: "DELETE",
      });
      if (state.currentConversationId === conversationId) {
        newChat();
      }
      await loadConversations();
      showToast("Conversation deleted.");
    } catch (err) {
      showToast("Could not delete: " + err.message);
    }
  }

  /* ------------------------------ Rendering ----------------------------- */
  function normalizeCitation(item, evidence) {
    if (!item || typeof item !== "object") return {};
    let out = item;
    if (item.raw || item.resolved) {
      const raw = item.raw || {};
      const resolved = item.resolved || {};
      out = {
        valid: item.valid !== false,
        errors: item.errors || [],
        evidence_number:
          raw.evidence_number != null ? raw.evidence_number : resolved.evidence_number,
        circular_id: raw.circular_id || resolved.circular_id,
        reference: raw.reference || resolved.reference,
        chunk_id: raw.chunk_id || resolved.chunk_id,
        section: raw.section || resolved.section,
        quote: raw.quote,
      };
    }
    if ((!out.circular_id || !out.reference) && Array.isArray(evidence)) {
      const match = evidence.find(function (e) {
        return out.chunk_id && e.chunk_id === out.chunk_id;
      });
      if (match) {
        out.circular_id = out.circular_id || match.circular_id;
        out.reference = out.reference || match.rbi_circular_no || match.circular_number;
        out.section = out.section || match.section_heading;
      }
    }
    return out;
  }

  function renderCitationsHtml(citations, evidence) {
    if (!Array.isArray(citations) || !citations.length) return "";
    const cards = citations
      .map(function (rawItem) {
        const c = normalizeCitation(rawItem, evidence);
        const invalid = c.valid === false;
        const topParts = [];
        if (c.circular_id) {
          topParts.push('<span class="citation-id">circular ' + escapeHtml(c.circular_id) + "</span>");
        }
        if (c.reference) {
          topParts.push("<span>" + escapeHtml(c.reference) + "</span>");
        }
        if (c.chunk_id) {
          topParts.push('<span class="citation-id">' + escapeHtml(c.chunk_id) + "</span>");
        }
        const errors =
          invalid && Array.isArray(c.errors) && c.errors.length
            ? '<div class="citation-invalid-note">' + escapeHtml(c.errors.join("; ")) + "</div>"
            : invalid
            ? '<div class="citation-invalid-note">Citation did not verify against retrieved evidence.</div>'
            : "";
        return (
          '<div class="citation-card' +
          (invalid ? " invalid" : "") +
          '">' +
          '<div class="citation-top">' +
          topParts.join("") +
          "</div>" +
          (c.section ? '<div class="citation-section">Section: ' + escapeHtml(c.section) + "</div>" : "") +
          (c.quote ? '<div class="citation-quote">“' + escapeHtml(c.quote) + "”</div>" : "") +
          errors +
          "</div>"
        );
      })
      .join("");
    return (
      '<div class="citations">' +
      '<div class="section-title">Citations</div>' +
      cards +
      "</div>"
    );
  }

  function renderEvidenceHtml(evidence, retrievalMeta) {
    if (!Array.isArray(evidence) || !evidence.length) return "";
    const warnings =
      retrievalMeta && Array.isArray(retrievalMeta.warnings) && retrievalMeta.warnings.length
        ? '<div class="warning-box">' +
          escapeHtml(retrievalMeta.warnings.join(" · ")) +
          "</div>"
        : "";
    const items = evidence
      .map(function (ev, idx) {
        const scores = ev.scores || {};
        const scoreChips = Object.keys(scores)
          .filter(function (k) {
            return scores[k] !== null && scores[k] !== undefined;
          })
          .map(function (k) {
            const val = typeof scores[k] === "number" ? scores[k].toFixed(4) : scores[k];
            return '<span class="score-chip">' + escapeHtml(k) + " " + escapeHtml(val) + "</span>";
          })
          .join("");
        const ref = ev.rbi_circular_no || ev.circular_number || "";
        const title = ev.title || "(untitled circular)";
        return (
          '<div class="evidence-item">' +
          '<div class="evidence-head">' +
          "<span>[" +
          (idx + 1) +
          "] " +
          escapeHtml(title) +
          "</span>" +
          (ev.circular_id
            ? '<span class="citation-id">circular ' + escapeHtml(ev.circular_id) + "</span>"
            : "") +
          "</div>" +
          '<div class="evidence-sub">' +
          (ref ? escapeHtml(ref) + " · " : "") +
          (ev.section_heading ? escapeHtml(ev.section_heading) + " · " : "") +
          (ev.chunk_id ? escapeHtml(ev.chunk_id) : "") +
          "</div>" +
          (scoreChips ? '<div class="evidence-scores">' + scoreChips + "</div>" : "") +
          (ev.text ? '<div class="evidence-text">' + escapeHtml(ev.text) + "</div>" : "") +
          "</div>"
        );
      })
      .join("");
    return (
      '<details class="evidence-box">' +
      "<summary>Evidence (" +
      evidence.length +
      " chunk" +
      (evidence.length === 1 ? "" : "s") +
      ")</summary>" +
      warnings +
      '<div class="evidence-list">' +
      items +
      "</div>" +
      "</details>"
    );
  }

  function statusInfo(message) {
    const answerStatus = String(message.answer_status || "").toLowerCase();
    const genStatus = String(message.generation_status || "").toLowerCase();
    if (answerStatus === "answered") return { cls: "answered", label: "Answered" };
    if (answerStatus === "insufficient_evidence") {
      return { cls: "insufficient_evidence", label: "Insufficient evidence" };
    }
    if (answerStatus === "blocked" || genStatus === "blocked") return { cls: "blocked", label: "Blocked" };
    if (answerStatus === "error" || genStatus === "failed") return { cls: "error", label: "Error" };
    if (answerStatus) return { cls: answerStatus, label: answerStatus.replace(/_/g, " ") };
    return { cls: "answered", label: "Completed" };
  }

  function providerLabel(provider) {
    const p = String(provider || "").toLowerCase();
    if (p === "gemini") return "Gemini";
    if (p === "local") return "Ollama (local)";
    return provider || "Model";
  }

  function renderUserMessage(message) {
    return (
      '<div class="msg user">' +
      '<div class="user-bubble">' +
      escapeHtml(message.content || "") +
      "</div>" +
      "</div>"
    );
  }

  function renderAssistantMessage(message, index) {
    if (message.loading) {
      const provider = message.provider === "local" ? "local Ollama model" : "Gemini";
      return (
        '<div class="msg assistant">' +
        '<div class="avatar">AI</div>' +
        '<div class="assistant-wrap">' +
        '<div class="msg-meta"><span class="model-chip">' +
        escapeHtml(providerLabel(message.provider) + " · " + (message.model || "")) +
        "</span><span>Searching ACTIVE RBI circulars &amp; generating answer</span>" +
        '<span class="loading-dots"><span></span><span></span><span></span></span></div>' +
        '<div class="assistant-card"><div class="answer-content">Retrieving evidence, reranking locally, and generating a cited answer…</div></div>' +
        "</div>" +
        "</div>"
      );
    }

    const status = statusInfo(message);
    const citations = message.citations || [];
    const evidence = message.evidence || [];
    const retrievalMeta = message.retrieval_meta || {};
    const generationMeta = message.generation_meta || {};
    const timings = (generationMeta && generationMeta.timings) || (message.metadata && message.metadata.timings) || {};
    const retrievalMs =
      timings.retrieval_ms != null
        ? timings.retrieval_ms
        : retrievalMeta.stats && retrievalMeta.stats.latency_ms
        ? retrievalMeta.stats.latency_ms.total
        : null;
    const generationMs = timings.generation_ms != null ? timings.generation_ms : null;
    const latencyMs = message.latency_ms != null ? message.latency_ms : timings.total_ms;

    let timingParts = [];
    if (retrievalMs != null) timingParts.push("retrieval " + Math.round(retrievalMs) + " ms");
    if (generationMs != null) timingParts.push("generation " + Math.round(generationMs) + " ms");
    if (!timingParts.length && latencyMs != null) timingParts.push("total " + Math.round(latencyMs) + " ms");

    const strengthParts = [];
    if (retrievalMeta.strength) strengthParts.push("evidence " + retrievalMeta.strength);
    if (retrievalMeta.confidence != null) {
      strengthParts.push("confidence " + Number(retrievalMeta.confidence).toFixed(3));
    }

    const errorWarning =
      message.error && (message.answer_status === "error" || message.answer_status === "blocked")
        ? '<div class="warning-box">' + escapeHtml(message.error) + "</div>"
        : "";

    const isErrorCard = status.cls === "error" || status.cls === "blocked";

    return (
      '<div class="msg assistant">' +
      '<div class="avatar">AI</div>' +
      '<div class="assistant-wrap">' +
      '<div class="msg-meta">' +
      '<span class="model-chip">' +
      escapeHtml(providerLabel(message.provider || generationMeta.provider) + " · " + (message.model || generationMeta.model || "unknown")) +
      "</span>" +
      '<span class="status-badge ' +
      status.cls +
      '">' +
      escapeHtml(status.label) +
      "</span>" +
      (strengthParts.length ? "<span>" + escapeHtml(strengthParts.join(" · ")) + "</span>" : "") +
      (message.created_at ? "<span>" + escapeHtml(formatDate(message.created_at)) + "</span>" : "") +
      "</div>" +
      '<div class="assistant-card' +
      (isErrorCard ? " error-card" : "") +
      '">' +
      '<div class="answer-content">' +
      renderMarkdown(message.content || "") +
      "</div>" +
      errorWarning +
      renderCitationsHtml(citations, evidence) +
      renderEvidenceHtml(evidence, retrievalMeta) +
      '<div class="answer-actions">' +
      (message.content
        ? '<button class="mini-btn copy-answer" type="button" data-msg-index="' +
          index +
          '">Copy answer</button>'
        : "") +
      (timingParts.length ? '<span class="timing-text">' + escapeHtml(timingParts.join(" · ")) + "</span>" : "") +
      "</div>" +
      "</div>" +
      "</div>" +
      "</div>"
    );
  }

  function renderMessages() {
    if (!els.messages || !els.welcome) return;
    if (!state.messages.length) {
      els.messages.innerHTML = "";
      els.welcome.style.display = "";
      return;
    }
    els.welcome.style.display = "none";
    const html = state.messages
      .map(function (message, idx) {
        if (message.role === "user") return renderUserMessage(message);
        return renderAssistantMessage(message, idx);
      })
      .join("");
    els.messages.innerHTML = html;
  }

  /* ------------------------------- Chat --------------------------------- */
  async function submitQuestion(questionText) {
    const question = (questionText != null ? questionText : els.questionInput.value).trim();
    if (!question || state.sending) return;
    if (!state.selected) {
      showToast("Select an available model in the top bar first.");
      return;
    }
    const selection = state.selected;
    state.sending = true;
    setComposerDisabled(true);

    const nowIso = new Date().toISOString();
    const originalQuestion = els.questionInput.value;
    els.questionInput.value = "";
    autoResizeInput();

    state.messages = state.messages.concat([
      {
        role: "user",
        content: question,
        provider: selection.provider,
        model: selection.model,
        created_at: nowIso,
      },
      {
        role: "assistant",
        loading: true,
        provider: selection.provider,
        model: selection.model,
        created_at: nowIso,
      },
    ]);
    renderMessages();
    scrollToBottom();

    try {
      const data = await fetchJson("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: question,
          provider: selection.provider,
          model: selection.model,
          conversation_id: state.currentConversationId,
        }),
      });

      if (data.conversation && data.conversation.conversation_id) {
        state.currentConversationId = data.conversation.conversation_id;
        setTitle(data.conversation.title || "Chat");
      }
      if (Array.isArray(data.messages)) {
        state.messages = data.messages;
      } else if (data.answer) {
        state.messages = state.messages.filter(function (m) {
          return !m.loading;
        });
        state.messages.push({
          role: "assistant",
          content: data.answer.answer || data.answer.error || "",
          provider: data.answer.provider || selection.provider,
          model: data.answer.model || selection.model,
          answer_status: data.answer.answer_status,
          generation_status: data.answer.generation_status,
          citations: data.answer.citations || [],
          evidence: data.answer.evidence || [],
          retrieval_meta: data.answer.retrieval_meta || {},
          generation_meta: data.answer.generation_meta || {},
          error: data.answer.error,
          latency_ms: data.answer.latency_ms,
          created_at: new Date().toISOString(),
        });
      }
      if (data.warning) showToast(data.warning);
      renderMessages();
      scrollToBottom();
      loadConversations();
      loadHealth();
    } catch (err) {
      state.messages = state.messages.filter(function (m) {
        return !m.loading;
      });
      state.messages.push({
        role: "assistant",
        content: "Request failed: " + err.message,
        provider: selection.provider,
        model: selection.model,
        answer_status: "error",
        generation_status: "failed",
        error: err.message,
        created_at: new Date().toISOString(),
      });
      renderMessages();
      scrollToBottom();
      showToast("Request failed: " + err.message);
    } finally {
      state.sending = false;
      setComposerDisabled(false);
      updateSendAvailability();
      if (!els.questionInput.value && originalQuestion && document.activeElement === document.body) {
        // keep input cleared on success
      }
      els.questionInput.focus();
    }
  }

  /* ------------------------------- Events ------------------------------- */
  function bindEvents() {
    els.composer.addEventListener("submit", function (e) {
      e.preventDefault();
      submitQuestion();
    });

    els.questionInput.addEventListener("input", autoResizeInput);
    els.questionInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        submitQuestion();
      }
    });

    els.modelSelect.addEventListener("change", function () {
      const value = els.modelSelect.value || "";
      const parts = value.split("::");
      if (parts.length === 2) {
        state.selected = { provider: parts[0], model: parts.slice(1).join("::") };
        saveSelectedModel(state.selected);
      } else {
        state.selected = null;
      }
      updateModelHint();
      updateSendAvailability();
    });

    els.newChatBtn.addEventListener("click", newChat);

    els.conversationList.addEventListener("click", function (e) {
      const deleteBtn = e.target.closest(".conv-delete");
      if (deleteBtn) {
        e.stopPropagation();
        deleteConversation(deleteBtn.dataset.deleteId);
        return;
      }
      const item = e.target.closest(".conv-item");
      if (item) {
        openConversation(item.dataset.id);
      }
    });

    els.conversationList.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") {
        const item = e.target.closest(".conv-item");
        if (item) {
          e.preventDefault();
          openConversation(item.dataset.id);
        }
      }
    });

    els.messages.addEventListener("click", function (e) {
      const copyBtn = e.target.closest(".copy-answer");
      if (!copyBtn) return;
      const idx = Number(copyBtn.dataset.msgIndex);
      const msg = state.messages[idx];
      if (!msg || !msg.content) return;
      const text = String(msg.content);
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard
          .writeText(text)
          .then(function () {
            showToast("Answer copied to clipboard.");
          })
          .catch(function () {
            showToast("Could not copy to clipboard.");
          });
      }
    });

    document.querySelectorAll(".suggestion").forEach(function (btn) {
      btn.addEventListener("click", function () {
        submitQuestion(btn.dataset.question || btn.textContent || "");
      });
    });

    els.refreshConvsBtn.addEventListener("click", function () {
      loadConversations().then(function () {
        showToast("Conversations refreshed.");
      });
    });

    els.refreshModelsBtn.addEventListener("click", function () {
      loadModels().then(function () {
        loadHealth();
        showToast("Models refreshed.");
      });
    });

    els.importBtn.addEventListener("click", async function () {
      els.importBtn.disabled = true;
      const original = els.importBtn.textContent;
      els.importBtn.textContent = "Importing…";
      try {
        const data = await fetchJson("/api/import-existing", { method: "POST", body: "{}" });
        const s = data.stats || {};
        showToast(
          "Imported " +
            (s.conversations_imported || 0) +
            " new chat(s); skipped " +
            (s.conversations_skipped || 0) +
            " already present."
        );
        await loadConversations();
        await loadHealth();
      } catch (err) {
        showToast("Import failed: " + err.message);
      } finally {
        els.importBtn.disabled = false;
        els.importBtn.textContent = original;
      }
    });

    els.menuBtn.addEventListener("click", openMobileSidebar);
    els.sidebarBackdrop.addEventListener("click", closeMobileSidebar);

    // Delegated delete button also supports keyboard activation on mobile.
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeMobileSidebar();
    });
  }

  async function init() {
    els.sidebar = $("sidebar");
    els.sidebarBackdrop = $("sidebarBackdrop");
    els.menuBtn = $("menuBtn");
    els.newChatBtn = $("newChatBtn");
    els.refreshConvsBtn = $("refreshConvsBtn");
    els.conversationList = $("conversationList");
    els.chatTitle = $("chatTitle");
    els.modelSelect = $("modelSelect");
    els.refreshModelsBtn = $("refreshModelsBtn");
    els.modelHint = $("modelHint");
    els.chatScroll = $("chatScroll");
    els.welcome = $("welcome");
    els.messages = $("messages");
    els.composer = $("composer");
    els.questionInput = $("questionInput");
    els.sendBtn = $("sendBtn");
    els.importBtn = $("importBtn");
    els.statusDb = $("statusDb");
    els.statusRetrieval = $("statusRetrieval");
    els.statusLocal = $("statusLocal");
    els.toast = $("toast");

    bindEvents();
    renderMessages();
    await Promise.allSettled([loadHealth(), loadModels(), loadConversations()]);
    updateSendAvailability();
    if (els.questionInput) els.questionInput.focus();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
