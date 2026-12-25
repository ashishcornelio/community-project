/**
 * LearnSphere AI - AI Doubt Solver
 * Interactive conversational assistant with Speech-to-Text and Text-to-Speech support.
 * Designed for Slide 25 Mockup 5.
 */

class DoubtSolver {
  constructor() {
    this.messagesContainer = null;
    this.chatInput = null;
    this.isListening = false;
    this.recognition = null;
    this.currentSpeech = null;
    this.initSpeechRecognition();
  }

  async init() {
    this.messagesContainer = document.getElementById("chat-messages");
    this.chatInput = document.getElementById("chat-input");
    this.classSelect = document.getElementById("doubt-class-select");
    this.subjectSelect = document.getElementById("doubt-subject-select");
    const sendBtn = document.getElementById("send-btn");
    const micBtn = document.getElementById("mic-btn");
    const clearChatBtn = document.getElementById("clear-chat-btn");

    if (this.classSelect && window.appState && window.appState.currentUser) {
      const match = String(window.appState.currentUser.grade || "").match(/(8|9|10)/);
      if (match) this.classSelect.value = match[1];
    }
    await this.loadConversationHistory();

    if (sendBtn) {
      sendBtn.addEventListener("click", () => this.handleSend());
    }

    if (this.chatInput) {
      this.chatInput.addEventListener("keypress", (e) => {
        if (e.key === "Enter") this.handleSend();
      });
    }

    if (micBtn) {
      micBtn.addEventListener("click", () => this.toggleVoiceRecognition());
    }

    if (clearChatBtn) {
      clearChatBtn.addEventListener("click", () => this.clearVisibleChat());
    }
  }

  async loadConversationHistory() {
    if (!this.messagesContainer) return;
    try {
      const response = await fetch("/api/doubt-conversations");
      const data = await response.json();
      if (!response.ok || !data.success) {
        throw new Error(data.error || "Could not load saved conversations");
      }

      this.messagesContainer.innerHTML = "";
      if (!data.conversations.length) {
        this.showEmptyConversationState();
        return;
      }
      data.conversations.forEach(conversation => {
        this.appendMessage(conversation.question, "user");
        this.appendMessage(conversation.answer, "ai", conversation.related_actions, {
          topic: conversation.topic,
          query: conversation.question
        });
      });
      this.scrollToLatest();
    } catch (error) {
      console.error("Conversation history load error:", error);
      this.messagesContainer.innerHTML = `<div class="chat-empty-state">Your saved conversations could not be loaded. Please refresh to try again.</div>`;
    }
  }

  showEmptyConversationState() {
    const emptyState = document.createElement("div");
    emptyState.className = "chat-empty-state";
    emptyState.textContent = "Your saved conversations will appear here.";
    this.messagesContainer.appendChild(emptyState);
  }

  scrollToLatest() {
    if (!this.messagesContainer) return;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        this.messagesContainer.scrollTop = this.messagesContainer.scrollHeight;
      });
    });
  }

  clearVisibleChat() {
    if (!this.messagesContainer) return;
    this.stopSpeech();
    this.messagesContainer.innerHTML = "";
    const emptyState = document.createElement("div");
    emptyState.className = "chat-empty-state";
    emptyState.textContent = "Chat cleared. Your saved answers are still available in Progress & Gaps.";
    this.messagesContainer.appendChild(emptyState);
  }

  initSpeechRecognition() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition) {
      this.recognition = new SpeechRecognition();
      this.recognition.continuous = false;
      this.recognition.interimResults = false;
      this.recognition.lang = "en-IN"; // English (India) default

      this.recognition.onresult = (event) => {
        const transcript = event.results[0][0].transcript;
        if (this.chatInput) {
          this.chatInput.value = transcript;
        }
        this.stopVoiceRecognition();
        this.handleSend();
      };

      this.recognition.onerror = () => {
        this.stopVoiceRecognition();
      };

      this.recognition.onend = () => {
        this.stopVoiceRecognition();
      };
    }
  }

  toggleVoiceRecognition() {
    if (!this.recognition) {
      alert("Speech recognition is not supported in this browser. Please use Chrome/Edge or type directly.");
      return;
    }

    if (this.isListening) {
      this.stopVoiceRecognition();
    } else {
      this.startVoiceRecognition();
    }
  }

  startVoiceRecognition() {
    if (!this.recognition) return;
    try {
      this.isListening = true;
      const micBtn = document.getElementById("mic-btn");
      if (micBtn) micBtn.classList.add("listening");
      this.recognition.start();
    } catch (err) {
      console.warn("Speech recognition start error:", err);
    }
  }

  stopVoiceRecognition() {
    this.isListening = false;
    const micBtn = document.getElementById("mic-btn");
    if (micBtn) micBtn.classList.remove("listening");
    if (this.recognition) {
      try { this.recognition.stop(); } catch(e) {}
    }
  }

  async handleSend() {
    if (!this.chatInput) return;
    const text = this.chatInput.value.trim();
    if (!text) return;

    // Append user message
    this.appendMessage(text, "user");
    this.chatInput.value = "";

    // Show loading typing indicator
    const typingId = this.showTypingIndicator();
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 45000);

    // Call API
    try {
      const activeLang = window.appState ? window.appState.currentLanguage : "en";
      const grade = this.classSelect ? `Class ${this.classSelect.value}` : null;
      const subject = this.subjectSelect ? this.subjectSelect.value : "Auto";
      const response = await fetch("/api/doubt-solver", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: text,
          subject: subject,
          language: activeLang,
          grade: grade
        }),
        signal: controller.signal
      });

      if (response.status === 401) {
        this.removeTypingIndicator(typingId);
        window.location.href = "/login";
        return;
      }

      const data = await response.json();
      this.removeTypingIndicator(typingId);

      if (data.success) {
        this.appendMessage(data.response, "ai", data.related_actions, {
          topic: data.topic,
          query: text
        });
      } else {
        this.appendMessage(data.error || "I couldn't process that question right now. Please try asking again!", "ai");
      }
    } catch (err) {
      this.removeTypingIndicator(typingId);
      const message = err.name === "AbortError"
        ? "The AI is taking too long to respond. Please try again."
        : "Network connection interrupted. Please try again.";
      this.appendMessage(message, "ai");
    } finally {
      clearTimeout(timeoutId);
    }
  }

  appendMessage(content, sender, actions = [], topicContext = {}) {
    if (!this.messagesContainer) return;
    this.messagesContainer.querySelector(".chat-empty-state")?.remove();

    const bubble = document.createElement("div");
    bubble.className = `chat-bubble ${sender}`;

    // Format content with simple markdown renderer
    const formattedHtml = this.formatMarkdown(content);
    bubble.innerHTML = formattedHtml;

    if (sender === "ai") {
      // Add text-to-speech controls
      const audioControls = document.createElement("div");
      audioControls.className = "audio-tts-controls";

      const speakBtn = document.createElement("button");
      speakBtn.className = "audio-tts-btn";
      speakBtn.innerHTML = "🔊 Listen to Explanation";
      speakBtn.onclick = () => this.speakText(content, speakBtn, stopBtn);
      audioControls.appendChild(speakBtn);

      const stopBtn = document.createElement("button");
      stopBtn.className = "audio-tts-stop-btn";
      stopBtn.textContent = "⏹ Stop Listening";
      stopBtn.hidden = true;
      stopBtn.onclick = () => this.stopSpeech();
      audioControls.appendChild(stopBtn);
      bubble.appendChild(audioControls);

      // Add related action pills if available
      if (actions && actions.length > 0) {
        const actionsDiv = document.createElement("div");
        actionsDiv.style.display = "flex";
        actionsDiv.style.gap = "0.5rem";
        actionsDiv.style.marginTop = "0.75rem";
        actionsDiv.style.flexWrap = "wrap";

        actions.forEach(action => {
          const actBtn = document.createElement("button");
          actBtn.className = "chip";
          actBtn.textContent = `⚡ ${action}`;
          actBtn.onclick = () => this.handleActionClick(action, topicContext);
          actionsDiv.appendChild(actBtn);
        });
        bubble.appendChild(actionsDiv);
      }
    }

    this.messagesContainer.appendChild(bubble);
    this.scrollToLatest();
  }

  showTypingIndicator() {
    const id = "typing-" + Date.now();
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble ai";
    bubble.id = id;
    bubble.textContent = "Thinking through your question...";
    this.messagesContainer.appendChild(bubble);
    this.scrollToLatest();
    return id;
  }

  removeTypingIndicator(id) {
    const el = document.getElementById(id);
    if (el) el.remove();
  }

  formatInlineMarkdown(text) {
    const cleanMath = String(text || "")
      .replace(/\\\[([\s\S]*?)\\\]/g, "$1")
      .replace(/\\\(([\s\S]*?)\\\)/g, "$1")
      .replace(/\$\$([\s\S]*?)\$\$/g, "$1")
      .replace(/\$([^$\n]+)\$/g, "$1")
      .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, "$1/$2")
      .replace(/\\sqrt\{([^{}]+)\}/g, "√($1)")
      .replace(/\\text\{([^{}]*)\}|\\mathrm\{([^{}]*)\}|\\mathbf\{([^{}]*)\}/g, "$1$2$3")
      .replace(/\\times/g, "×")
      .replace(/\\cdot/g, "·")
      .replace(/\\pm/g, "±")
      .replace(/\\leq/g, "≤")
      .replace(/\\geq/g, "≥")
      .replace(/\\neq/g, "≠")
      .replace(/\\approx/g, "≈")
      .replace(/\\pi/g, "π")
      .replace(/\\theta/g, "θ")
      .replace(/\\alpha/g, "α")
      .replace(/\\beta/g, "β")
      .replace(/\\Delta/g, "Δ")
      .replace(/\\([{}])/g, "$1");
    let html = cleanMath
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");

    // Render links first so underscores/asterisks inside URLs are never altered
    const links = [];
    html = html.replace(
      /\[([^\]]+)\]\((\/[^)\s]+|https?:\/\/[^)\s]+)\)/g,
      (_match, label, url) => {
        const isPageLink = /open/i.test(label) && /textbooks\/read/i.test(url);
        const cls = isPageLink ? "md-page-link" : "md-link";
        const anchor = `<a class="${cls}" href="${url}" target="_blank" rel="noopener">${label}</a>`;
        links.push(anchor);
        return `\u0000LINK${links.length - 1}\u0000`;
      }
    );

    html = html
      .replace(/`([^`]+)`/g, '<code class="md-inline-code">$1</code>')
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\w)/g, "$1<em>$2</em>");

    html = html.replace(/\u0000LINK(\d+)\u0000/g, (_m, idx) => links[Number(idx)] || "");
    return html;
  }

  formatMarkdown(text) {
    const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    const blocks = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      // Fenced code block
      if (trimmed.startsWith("```")) {
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++;
        const escaped = codeLines
          .join("\n")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;");
        blocks.push(`<pre class="md-code"><code>${escaped}</code></pre>`);
        continue;
      }

      const tableCells = value => value.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
      const isTableSeparator = value =>
        value.includes("|") && tableCells(value).every(cell => /^:?-{3,}:?$/.test(cell));
      if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1].trim())) {
        const headers = tableCells(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().includes("|")) {
          rows.push(tableCells(lines[i]));
          i++;
        }
        const headerHtml = headers.map(cell => `<th>${this.formatInlineMarkdown(cell)}</th>`).join("");
        const bodyHtml = rows.map(row =>
          `<tr>${headers.map((_header, index) =>
            `<td>${this.formatInlineMarkdown(row[index] || "")}</td>`
          ).join("")}</tr>`
        ).join("");
        blocks.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${headerHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`);
        continue;
      }

      // Horizontal rule
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        blocks.push('<hr class="md-divider">');
        i++;
        continue;
      }

      // Headings (#, ##, ###, ####)
      const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (headingMatch) {
        const level = headingMatch[1].length;
        const cls = level <= 2 ? "md-heading md-heading-lg" : "md-heading";
        blocks.push(`<h4 class="${cls}">${this.formatInlineMarkdown(headingMatch[2])}</h4>`);
        i++;
        continue;
      }

      // Blockquote (> ...)
      if (/^>\s?/.test(trimmed)) {
        const quoteLines = [];
        while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
          quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i++;
        }
        const quoteHtml = quoteLines.map(l => this.formatInlineMarkdown(l)).join("<br>");
        blocks.push(`<blockquote class="md-quote">${quoteHtml}</blockquote>`);
        continue;
      }

      // Unordered list (-, *, •)
      if (/^([-*•])\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^([-*•])\s+/.test(lines[i].trim())) {
          const itemText = lines[i].trim().replace(/^([-*•])\s+/, "");
          items.push(`<li>${this.formatInlineMarkdown(itemText)}</li>`);
          i++;
        }
        blocks.push(`<ul class="md-list">${items.join("")}</ul>`);
        continue;
      }

      // Ordered list (1. , 2. )
      if (/^\d+[.)]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
          const itemText = lines[i].trim().replace(/^\d+[.)]\s+/, "");
          items.push(`<li>${this.formatInlineMarkdown(itemText)}</li>`);
          i++;
        }
        blocks.push(`<ol class="md-list">${items.join("")}</ol>`);
        continue;
      }

      // Regular paragraph (group contiguous plain lines until blank line or block marker)
      const paraLines = [];
      while (i < lines.length) {
        const cur = lines[i].trim();
        if (
          !cur ||
          cur.startsWith("```") ||
          /^(-{3,}|\*{3,}|_{3,})$/.test(cur) ||
          /^(#{1,4})\s+/.test(cur) ||
          /^>\s?/.test(cur) ||
          /^([-*•])\s+/.test(cur) ||
          /^\d+[.)]\s+/.test(cur)
        ) {
          break;
        }
        paraLines.push(this.formatInlineMarkdown(cur));
        i++;
      }
      blocks.push(`<p class="md-paragraph">${paraLines.join("<br>")}</p>`);
    }

    return `<div class="md-content">${blocks.join("")}</div>`;
  }

  speakText(text, speakBtn, stopBtn) {
    if (!("speechSynthesis" in window)) {
      alert("Text-to-speech not supported in this browser.");
      return;
    }
    this.stopSpeech();

    // Clean markdown symbols for clearer speech
    const cleanSpeech = String(text || "")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/^#{1,4}\s+/gm, "")
      .replace(/^>\s?/gm, "")
      .replace(/^-{3,}$/gm, "")
      .replace(/\*\*|\*|`|✓|💡|📌|📖/g, "");
    const utterance = new SpeechSynthesisUtterance(cleanSpeech);

    const lang = window.appState ? window.appState.currentLanguage : "en";
    if (lang === "kn") utterance.lang = "kn-IN";
    else if (lang === "hi") utterance.lang = "hi-IN";
    else utterance.lang = "en-IN";

    utterance.rate = 0.95; // Slightly slower for better high-school comprehension
    this.currentSpeech = { utterance, speakBtn, stopBtn };
    speakBtn.disabled = true;
    stopBtn.hidden = false;
    utterance.onend = () => this.finishSpeech(utterance);
    utterance.onerror = () => this.finishSpeech(utterance);
    window.speechSynthesis.speak(utterance);
  }

  finishSpeech(utterance) {
    if (!this.currentSpeech || this.currentSpeech.utterance !== utterance) return;
    const { speakBtn, stopBtn } = this.currentSpeech;
    this.currentSpeech = null;
    speakBtn.disabled = false;
    stopBtn.hidden = true;
  }

  stopSpeech() {
    const speech = this.currentSpeech;
    this.currentSpeech = null;
    if (speech) {
      speech.speakBtn.disabled = false;
      speech.stopBtn.hidden = true;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  findRelatedTopic(context) {
    const topics = window.appState ? window.appState.allTopics || [] : [];
    const stopWords = new Set(["chapter", "class", "topic", "explain", "about", "what", "which", "from"]);
    const tokens = value => String(value || "").toLowerCase().match(/[a-z0-9]+/g)
      ?.filter(token => token.length > 2 && !stopWords.has(token)) || [];
    const sources = [context.topic, context.query].map(tokens).filter(source => source.length);

    for (const source of sources) {
      let bestTopic = null;
      let bestScore = 0;
      for (const topic of topics) {
        const topicTokens = new Set(tokens(`${topic.name} ${topic.slug} ${topic.summary}`));
        const score = source.filter(token => topicTokens.has(token)).length / source.length;
        if (score > bestScore) {
          bestTopic = topic;
          bestScore = score;
        }
      }
      if (bestScore >= 0.5) return bestTopic;
    }
    return null;
  }

  async handleActionClick(action, topicContext = {}) {
    const topic = this.findRelatedTopic(topicContext);
    if (action.includes("Quiz")) {
      window.navigateTo("quiz");
      if (topic && window.quizEngine) {
        window.quizEngine.currentTopicId = Number(topic.id);
        const select = document.getElementById("quiz-topic-select");
        if (select) select.value = String(topic.id);
        window.quizEngine.startQuizForTopic(topic.id);
      }
    } else if (action.includes("Notes")) {
      window.navigateTo("notes");
      if (topic) {
        if (window.loadNotesTopics) await window.loadNotesTopics(topic.slug);
        const select = document.getElementById("notes-topic-select");
        const hasTopicOption = select && Array.from(select.options).some(option => option.value === topic.slug);
        if (hasTopicOption) {
          select.value = topic.slug;
          const generateButton = document.getElementById("generate-notes-btn");
          if (generateButton) generateButton.click();
        } else {
          const output = document.getElementById("notes-output-area");
          if (output) {
            output.textContent = "Choose a Mathematics, Science, or Social Science topic to generate notes.";
          }
        }
      }
    }
  }
}

window.doubtSolver = new DoubtSolver();
