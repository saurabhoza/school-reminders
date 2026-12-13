const access = document.querySelector("#access");
const tokenInput = document.querySelector("#token");
const disconnect = document.querySelector("#disconnect");
const chat = document.querySelector("#chat");
const composer = document.querySelector("#composer");
const question = document.querySelector("#question");
const send = document.querySelector("#send");
const allEvents = document.querySelector("#all-events");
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
  allEvents.disabled = false;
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

function citationButton(citation) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "source-link";
  button.textContent = citation.email?.subject || citation.title;
  button.addEventListener("click", () => openCitation(citation.id));
  return button;
}

const eventDateFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/London", day: "numeric", month: "short", year: "numeric",
});

function appendEvents(article, {events, grouped}) {
  if (!events.length) return;
  const list = document.createElement("ul");
  list.className = "event-list";
  const pageSize = 8;
  const pageCount = Math.ceil(events.length / pageSize);
  let page = 0;
  const controls = document.createElement("div");
  controls.className = "event-pages";
  const previous = document.createElement("button");
  const next = document.createElement("button");
  const indicator = document.createElement("span");
  previous.type = next.type = "button";
  previous.textContent = "Previous events";
  next.textContent = "Next events";
  indicator.setAttribute("aria-live", "polite");
  controls.append(previous, indicator, next);

  function render() {
    list.replaceChildren();
    const first = page * pageSize;
    let group = null;
    for (const event of events.slice(first, first + pageSize)) {
      if (grouped && event.group !== group) {
        group = event.group;
        const heading = document.createElement("li");
        heading.className = "event-group";
        heading.textContent = { upcoming: "Upcoming", past: "Past", undated: "Date unconfirmed" }[group];
        list.append(heading);
      }
      const item = document.createElement("li");
      const title = document.createElement("strong");
      const details = document.createElement("p");
      title.textContent = event.title;
      const date = event.event_date
        ? eventDateFormatter.format(new Date(`${event.event_date}T12:00:00Z`))
        : "Date unconfirmed";
      details.textContent = `${date} · ${event.audience}`;
      item.append(title, details, citationButton(event.citation));
      list.append(item);
    }
    previous.disabled = page === 0;
    next.disabled = page + 1 === pageCount;
    indicator.textContent = `${first + 1}–${Math.min(first + pageSize, events.length)} of ${events.length}`;
  }
  previous.addEventListener("click", () => { page -= 1; render(); });
  next.addEventListener("click", () => { page += 1; render(); });
  render();
  article.append(list);
  if (pageCount > 1) article.append(controls);
}

function appendMessage(speaker, message, kind, citations = [], eventList = null) {
  const article = document.createElement("article");
  article.classList.add("message", kind);
  const name = document.createElement("p");
  name.className = "speaker";
  name.textContent = speaker;
  const text = document.createElement("p");
  text.textContent = message;
  article.append(name, text);
  for (const citation of citations) {
    article.append(citationButton(citation));
    if (citation.received_date) {
      const received = document.createElement("p");
      received.className = "source-meta";
      received.textContent = `Received ${citation.received_date}`;
      article.append(received);
    }
  }
  if (eventList) appendEvents(article, eventList);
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

async function sendMessage(message, showAll = false) {
  const active = session;
  if (!active || !message || send.disabled) return;

  send.disabled = true;
  allEvents.disabled = true;
  if (!showAll) question.value = "";
  appendMessage("You", message, "you");
  status.textContent = "Checking school mail…";
  try {
    const body = { message };
    if (active.context) body.context_citation_id = active.context;
    const result = showAll
      ? await request(active, "/api/v1/chat/events")
      : await request(active, "/api/v1/chat/query", body);
    if (active !== session) return;
    appendMessage("School Reminders", result.answer, result.status, result.citations, result.event_list);
    active.context = result.citations[0]?.id ?? null;
    status.textContent = "";
  } catch (error) {
    if (active === session) {
      if (!showAll) question.value = message;
      status.textContent = error instanceof TypeError ? "Could not reach the local API." : error.message;
    }
  } finally {
    if (active === session) {
      send.disabled = false;
      allEvents.disabled = false;
      question.focus();
    }
  }
}

composer.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(question.value.trim());
});
allEvents.addEventListener("click", () => sendMessage("Show me all events", true));

async function loadAccessMode() {
  try {
    const response = await fetch("/api/v1/chat/access");
    if (response.ok) {
      const mode = await response.json();
      allEvents.hidden = mode.calendar_available !== true;
      if (mode.token_required === false) {
        startSession(null);
        return;
      }
    }
  } catch {
    // Fall back to the token form if the server's access mode is unavailable.
  }
  access.hidden = false;
}

loadAccessMode();
