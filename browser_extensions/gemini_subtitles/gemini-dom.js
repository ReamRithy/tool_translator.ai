/* Fill every row, retain existing drafts, and leave submission to the user's Enter. */
globalThis.KhmerGeminiDOM = {
  text(editor) {
    return (editor.value ?? editor.innerText ?? editor.textContent ?? "")
      .replace(/\r\n?/g, "\n")
      .replace(/[\u200b-\u200d\ufeff]/g, "")
      .replace(/\u00a0/g, " ")
      .trim();
  },
  matchesPrompt(editor, prompt) {
    // Chromium can render a blank paragraph as two visual newlines. Normalize
    // those paragraph gaps only; retain every word, space and JSON character.
    const paragraphs = text => text.replace(/\r\n?/g, "\n").replace(/\n{2,}/g, "\n").trim();
    return paragraphs(this.text(editor)) === paragraphs(prompt);
  },
  visible(element) {
    return !!element && element.getClientRects().length > 0;
  },
  composer(doc) {
    return [...doc.querySelectorAll(
      'rich-textarea [contenteditable="true"], .ql-editor[contenteditable="true"], ' +
      '[contenteditable="true"][role="textbox"], [contenteditable="true"][aria-label], textarea[aria-label]'
    )].find(element => this.visible(element) && !element.closest("[data-studio-banner]"));
  },
  response(doc, requestId) {
    const generating = [...doc.querySelectorAll(
      'button[data-test-id="stop-button"], button[aria-label*="Stop response"], button[aria-label*="Stop generating"]'
    )].some(button => this.visible(button));
    // Read model replies only. The composer and user prompt contain the same
    // request ID, but must never be mistaken for a translation.
    const replies = [...doc.querySelectorAll(
      'model-response, [data-message-author-role="model"], .model-response-text, response-container, message-content'
    )].filter(el => !el.closest("user-query, rich-textarea")).reverse();
    for (const reply of replies) {
      const candidates = [];
      for (const code of reply.querySelectorAll("code, pre, code-block")) {
        const raw = (code.textContent || "").replace(/\r\n?/g, "\n").trim();
        const visibleText = this.text(code);
        if (visibleText) candidates.push(visibleText);
        if (raw && raw !== visibleText) candidates.push(raw);
      }
      candidates.push(this.text(reply));
      for (const candidate of candidates) {
        if (!candidate.includes(requestId)) continue;
        const start = candidate.indexOf("{");
        const end = candidate.lastIndexOf("}");
        if (start < 0 || end < start) continue;
        try {
          const body = JSON.parse(candidate.slice(start, end + 1));
          if (body.request_id === requestId && Array.isArray(body.translations)) {
            return {kind: "response", text: candidate.slice(start, end + 1), generating};
          }
        } catch (_) { /* Incomplete streamed JSON; wait for more text. */ }
      }
    }
    return {kind: "waiting", text: "", generating};
  },
  fill(doc, editor, prompt) {
    if (this.text(editor)) throw new Error("Gemini already has a draft. Open a new chat, then retry from the studio.");
    editor.focus();
    if (editor.tagName === "TEXTAREA") {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
      setter.call(editor, prompt);
      editor.dispatchEvent(new Event("input", {bubbles: true}));
    } else {
      const selection = doc.getSelection();
      const range = doc.createRange();
      range.selectNodeContents(editor);
      selection.removeAllRanges();
      selection.addRange(range);
      doc.execCommand("insertText", false, prompt);
      if (!this.matchesPrompt(editor, prompt)) {
        // Some editor versions disable execCommand. Keep all text in one input event.
        editor.textContent = prompt;
        editor.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "insertText", data: prompt}));
      }
    }
    if (!this.matchesPrompt(editor, prompt)) throw new Error("Gemini did not accept all subtitle text. Nothing was submitted. Paste the copied prompt manually.");
  },
  focusEnd(doc, editor) {
    editor.focus();
    if (editor.tagName === "TEXTAREA") {
      editor.setSelectionRange(editor.value.length, editor.value.length);
    } else {
      const range = doc.createRange();
      range.selectNodeContents(editor);
      range.collapse(false);
      const selection = doc.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }
  }
};
