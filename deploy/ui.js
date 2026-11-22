"use strict";

const byId = (id) => document.getElementById(id);

async function postGame(path, payload) {
  const result = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  });
  const data = await result.json();
  if (!result.ok) throw new Error(data.error || `HTTP ${result.status}`);
  return data;
}

function showResult(element, message, state = "") {
  element.textContent = message;
  element.dataset.state = state;
}

function attachGame(render) {
  const storageKey = `vka-${document.body.dataset.game}`;
  let ticket;
  const newButton = byId("new-case");
  const ticketText = byId("case-number");
  const status = byId("result");
  const submit = byId("submission");
  const answer = byId("answer");

  const restore = (data) => {
    ticket = data;
    ticketText.textContent = ticket.case;
    byId("workspace").hidden = false;
    answer.value = "";
    showResult(status, "");
    render(ticket);
  };

  try {
    const previous = JSON.parse(localStorage.getItem(storageKey));
    if (previous && /^[0-9a-f]{24}\.[0-9a-f]{32}$/.test(previous.case)) restore(previous);
  } catch {
  }

  newButton.addEventListener("click", async () => {
    newButton.disabled = true;
    showResult(status, "");
    try {
      const data = await postGame("/api/case", {});
      restore(data);
      try { localStorage.setItem(storageKey, JSON.stringify(data)); } catch {}
    } catch (failure) {
      showResult(status, failure.message, "error");
    } finally {
      newButton.disabled = false;
    }
  });

  submit.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!ticket) return;
    const button = submit.querySelector("button");
    button.disabled = true;
    showResult(status, "Проверяется…");
    try {
      const data = await postGame("/api/submit", {case: ticket.case, answer: answer.value});
      showResult(status, data.flag, "ok");
    } catch (failure) {
      showResult(status, failure.message, "error");
    } finally {
      button.disabled = false;
    }
  });
}
