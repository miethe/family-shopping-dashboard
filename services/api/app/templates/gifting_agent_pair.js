"use strict";

const form = document.getElementById("pair");
const status = document.getElementById("status");
const code = document.getElementById("code");
const submit = form.querySelector("button");
const root = "/api/v1";
const token = localStorage.getItem("auth_token");

async function account() {
  if (!token) {
    status.textContent = "Sign in to Confetti in this browser, then open this page again.";
    return;
  }
  try {
    const response = await fetch(`${root}/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      redirect: "error",
    });
    if (!response.ok) {
      status.textContent = "Sign in to Confetti again, then reopen this page.";
      return;
    }
    const viewer = await response.json();
    status.textContent = `Signed in as ${viewer.email}.`;
    form.hidden = false;
  } catch {
    status.textContent = "Confetti could not check your sign-in. Reload to try again.";
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (localStorage.getItem("auth_token") !== token) {
    form.hidden = true;
    status.textContent = "The signed-in account changed. Reload to review the active account.";
    return;
  }
  submit.disabled = true;
  try {
    const response = await fetch(`${root}/gifting/chat/pair/approve`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ code: code.value.trim().toUpperCase() }),
      cache: "no-store",
      redirect: "error",
    });
    if (response.ok) {
      form.hidden = true;
      code.value = "";
      status.textContent = "Pairing approved. Return to your terminal to finish.";
    } else {
      status.textContent = "This code could not be approved. Check it or start a new pairing.";
    }
  } catch {
    status.textContent = "Confetti could not approve this code. Try again.";
  } finally {
    submit.disabled = false;
  }
});

account();
