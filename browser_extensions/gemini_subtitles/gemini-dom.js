/* Fill every row, retain existing drafts, and leave submission to the user's Enter. */
globalThis.KhmerGeminiDOM = {
  text(editor) {
    return (editor.value ?? editor.innerText ?? editor.textContent ?? "").replace(/\r\n?/g, "\n").trim();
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
