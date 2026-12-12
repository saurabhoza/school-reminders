const access = document.querySelector("#access");
const tokenInput = document.querySelector("#token");
const disconnect = document.querySelector("#disconnect");
const chat = document.querySelector("#chat");
const composer = document.querySelector("#composer");
const question = document.querySelector("#question");
const send = document.querySelector("#send");
const transcript = document.querySelector("#transcript");
const status = document.querySelector("#chat-status");
const dialog = document.querySelector("#citation");
const citationTitle = document.querySelector("#citation-title");
const citationStatus = document.querySelector("#citation-status");
const citationQuote = document.querySelector("#citation-quote");
const citationDate = document.querySelector("#citation-date");
const citationEmail = document.querySelector("#citation-email");
const citationBody = document.querySelector("#citation-body");

let session = null;
let citationRequest = null;

document.querySelector("#close-citation").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => { citationRequest = null; });

function startSession(token) {
  session = { token, context: null, controller: new AbortController() };
  tokenInput.value = "";
  access.hidden = true;
  chat.hidden = false;
  disconnect.hidden = !token;
  question.focus();
}

access.addEventListener("submit", (event) => {
  event.preventDefault();
  const token = tokenInput.value.trim();
  if (token) startSession(token);
});

disconnect.addEventListener("click", () => {
  session.controller.abort();
  session = null;
  dialog.close();
  citationQuote.textContent = "";
  citationDate.textContent = "";
  citationBody.textContent = "";
  citationStatus.textContent = "";
  citationTitle.textContent = "Source passage";
  transcript.replaceChildren();
  question.value = "";
  send.disabled = false;
  status.textContent = "";
  chat.hidden = true;
  disconnect.hidden = true;
  access.hidden = false;
  tokenInput.focus();
});

async function request(active, path, body) {
  const headers = {};
  if (active.token) headers.Authorization = `Bearer ${active.token}`;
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
    button.textContent = citation.email?.subject || citation.title;
    button.addEventListener("click", () => openCitation(citation.id));
    article.append(button);
    if (citation.received_date) {
      const received = document.createElement("p");
      received.className = "source-meta";
      received.textContent = `Received ${citation.received_date}`;
      article.append(received);
    }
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
  citationDate.hidden = true;
  citationEmail.hidden = true;
  dialog.showModal();
  try {
    const citation = await request(active, `/api/v1/chat/citations/${encodeURIComponent(id)}`);
    if (active !== session || citationRequest !== loading) return;
    citationTitle.textContent = citation.email?.subject || citation.title;
    if (citation.received_date) {
      citationDate.textContent = `Received ${citation.received_date}`;
      citationDate.hidden = false;
    }
    citationQuote.textContent = citation.quote;
    if (citation.email?.body != null) {
      citationBody.textContent = citation.email.body;
      citationEmail.hidden = false;
    }
    citationQuote.hidden = citation.email?.body?.trim() === citation.quote.trim();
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

async function loadAccessMode() {
  try {
    const response = await fetch("/api/v1/chat/access");
    if (response.ok && (await response.json()).token_required === false) {
      startSession(null);
      return;
    }
  } catch {
    // Fall back to the token form if the server's access mode is unavailable.
  }
  access.hidden = false;
}

loadAccessMode();
