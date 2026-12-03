(() => {
  const params = new URLSearchParams(location.hash.slice(1));
  const port = Number(params.get("khmer_studio_port"));
  const token = params.get("khmer_studio_token");
  const pairing = token ? chrome.runtime.sendMessage({type: "studio-connect", port, token}) : Promise.resolve();
  if (token) history.replaceState(null, "", location.pathname + location.search);
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const dom = globalThis.KhmerGeminiDOM;
  function banner(message) {
    let box = document.querySelector("[data-studio-banner]");
    if (!box) {
      box = document.createElement("div");
      box.dataset.studioBanner = "true";
      Object.assign(box.style, {position: "fixed", top: "8px", left: "50%", transform: "translateX(-50%)",
        zIndex: "2147483647", background: "#12243a", color: "#e6f3ff", border: "1px solid #76c7ff",
        borderRadius: "12px", padding: "12px 18px", maxWidth: "680px", font: "14px sans-serif",
        boxShadow: "0 4px 16px #0006", pointerEvents: "none"});
      document.body.appendChild(box);
    }
    box.textContent = `Khmer AI Voice Studio: ${message}`;
  }
  async function state(job, value, message = "") {
    const result = await chrome.runtime.sendMessage({type: "studio-state", request_id: job.request_id, state: value, message});
    if (result.error || !result.ok) throw new Error(result.error || "Studio is no longer connected.");
  }
  (async () => {
    await pairing;
    while (!document.body) await sleep(100);
    const job = await chrome.runtime.sendMessage({type: "studio-job"});
    if (!job || !job.connected || job.error) return;
    if (job.state !== "waiting") {
      banner("If your subtitle prompt is ready, press Enter to translate it into Khmer. After translation, Copy the complete JSON response to return it to the app.");
      return;
    }
    banner("Waiting for Gemini. Sign in if needed; your subtitle request will be filled automatically.");
    try {
      let editor;
      const deadline = Date.now() + 180000;
      while (!(editor = dom.composer(document)) && Date.now() < deadline) await sleep(1000);
      if (!editor) throw new Error("Gemini's input was not found. Sign in, then retry from the studio, or paste the copied prompt manually.");
      if (dom.text(editor)) throw new Error("Gemini already has a draft. Start a new chat, then retry from the studio.");
      await state(job, "claimed");
      dom.fill(document, editor, job.prompt);
      await state(job, "inserted");
      // Sending remains a native Gemini action initiated by the user's Enter.
      // Focus after the async acknowledgement so Enter works immediately.
      dom.focusEnd(document, editor);
      banner("All subtitle rows are ready. Press Enter to translate them into Khmer. When Gemini finishes, click Copy on the complete JSON response to import it automatically.");
    } catch (error) {
      banner(error.message);
      await state(job, "error", error.message).catch(() => {});
    }
  })().catch(() => {});
})();
