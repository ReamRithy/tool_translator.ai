/* Only a Gemini tab paired by a desktop-generated URL may read its pending job. */
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (!sender.tab || !sender.url || new URL(sender.url).origin !== "https://gemini.google.com") return;
  const storageKey = `studio-tab-${sender.tab.id}`;
  (async () => {
    if (message.type === "studio-connect") {
      if (!Number.isInteger(message.port) || message.port < 1 || message.port > 65535 ||
          !/^[a-f0-9]{64}$/.test(message.token)) throw new Error("Invalid studio connection.");
      await chrome.storage.session.set({[storageKey]: {port: message.port, token: message.token}});
      return {ok: true};
    }
    if (!["studio-job", "studio-state"].includes(message.type)) throw new Error("Unknown request.");
    const config = (await chrome.storage.session.get(storageKey))[storageKey];
    if (!config) return {connected: false};
    const options = {headers: {"X-Studio-Token": config.token}, cache: "no-store",
                     signal: AbortSignal.timeout(5000)};
    let path = "/job";
    if (message.type === "studio-state") {
      path = "/state";
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify({request_id: message.request_id, state: message.state,
                                    message: String(message.message || "").slice(0, 300)});
    }
    const response = await fetch(`http://127.0.0.1:${config.port}${path}`, options);
    if (!response.ok) throw new Error(`Studio connection returned ${response.status}.`);
    return {connected: true, ...await response.json()};
  })().then(reply, () => reply({error: "Could not reach Khmer AI Voice Studio. Keep the app open, then click Translate with Gemini again."}));
  return true;
});

chrome.tabs.onRemoved.addListener(tabId => chrome.storage.session.remove(`studio-tab-${tabId}`));
