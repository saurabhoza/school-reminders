const access = document.querySelector("#access");
const tokenInput = document.querySelector("#token");
const disconnect = document.querySelector("#disconnect");
const chat = document.querySelector("#chat");
const composer = document.querySelector("#composer");
const question = document.querySelector("#question");
const send = document.querySelector("#send");
const transcript = document.querySelector("#transcript");
const examples = document.querySelector("#examples");
const status = document.querySelector("#chat-status");
const dialog = document.querySelector("#citation");
const citationTitle = document.querySelector("#citation-title");
const citationStatus = document.querySelector("#citation-status");
const citationQuote = document.querySelector("#citation-quote");

let session = null;
let citationRequest = null;

document.querySelector("#close-citation").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => { citationRequest = null; });

access.addEventListener("submit", (event) => {
  event.preventDefault();
  const token = tokenInput.value.trim();
  if (!token) return;
  session = { token, context: null, controller: new AbortController() };
  tokenInput.value = "";
  access.hidden = true;
  chat.hidden = false;
  disconnect.hidden = false;
  question.focus();
});

disconnect.addEventListener("click", () => {
  session.controller.abort();
  session = null;
  dialog.close();
  citationQuote.textContent = "";
  citationStatus.textContent = "";
  citationTitle.textContent = "Source passage";
  transcript.replaceChildren();
  question.value = "";
  send.disabled = false;
  status.textContent = "";
  examples.hidden = false;
  chat.hidden = true;
  disconnect.hidden = true;
  access.hidden = false;
  tokenInput.focus();
});

for (const example of examples.querySelectorAll("button")) {
  example.addEventListener("click", () => {
    question.value = example.textContent;
    question.focus();
  });
}

async function request(active, path, body) {
  const headers = { Authorization: `Bearer ${active.token}` };
  const options = { headers, signal: active.controller.signal };
  if (body) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (!response.ok) {
    const errors = {
      401: "Access token rejected. Disconnect and enter the current local token.",
      404: "This source passage is no longer available.",
    };
    throw new Error(errors[response.status] || "Chat is temporarily unavailable. Try again.");
  }
  return response.json();
}

function appendMessage(speaker, message, kind, citations = []) {
  const article = document.createElement("article");
  article.classList.add("message", kind);
  const name = document.createElement("p");
  name.className = "speaker";
  name.textContent = speaker;
  const text = document.createElement("p");
  text.textContent = message;
  article.append(name, text);
  for (const citation of citations) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "source-link";
    button.textContent = citation.title;
    button.addEventListener("click", () => openCitation(citation.id));
    article.append(button);
  }
  transcript.append(article);
  transcript.scrollTop = transcript.scrollHeight;
}

async function openCitation(id) {
  const active = session;
  if (!active) return;
  const loading = Symbol();
  citationRequest = loading;
  citationTitle.textContent = "Source passage";
  citationStatus.textContent = "Loading source…";
  citationQuote.hidden = true;
  dialog.showModal();
  try {
    const citation = await request(active, `/api/v1/chat/citations/${encodeURIComponent(id)}`);
    if (active !== session || citationRequest !== loading) return;
    citationTitle.textContent = citation.title;
    citationQuote.textContent = citation.quote;
    citationQuote.hidden = false;
    citationStatus.textContent = "";
  } catch (error) {
    if (active === session && citationRequest === loading) {
      citationStatus.textContent = error instanceof TypeError ? "Could not reach the local API." : error.message;
    }
  }
}

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const active = session;
  const message = question.value.trim();
  if (!active || !message || send.disabled) return;

  send.disabled = true;
  question.value = "";
  examples.hidden = true;
  appendMessage("You", message, "you");
  status.textContent = "Checking school mail…";
  try {
    const body = { message };
    if (active.context) body.context_citation_id = active.context;
    const result = await request(active, "/api/v1/chat/query", body);
    if (active !== session) return;
    appendMessage("School Reminders", result.answer, result.status, result.citations);
    active.context = result.citations[0]?.id ?? null;
    status.textContent = "";
  } catch (error) {
    if (active === session) {
      question.value = message;
      status.textContent = error instanceof TypeError ? "Could not reach the local API." : error.message;
    }
  } finally {
    if (active === session) {
      send.disabled = false;
      question.focus();
    }
  }
});
