"use strict";
const form = document.querySelector("form");
const input = document.getElementById("code");
const button = form.querySelector("button");
const message = document.getElementById("status");
form.addEventListener("submit", async event => {
  event.preventDefault();
  button.disabled = true;
  message.textContent = "Checking access…";
  try {
    const response = await fetch("/auth/review", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({code:input.value.trim()}), redirect:"error", cache:"no-store",
    });
    if (response.ok) {
      location.replace("/draft/preparation");
      return;
    }
    message.textContent = response.status === 429 ? "Please wait a minute and try again."
      : response.status === 401 ? "Invalid or expired code. Check your invitation."
      : "Access unavailable. Please try again.";
  } catch {
    message.textContent = "Connection interrupted. Please try again.";
  } finally {
    input.value = "";
    button.disabled = false;
  }
});
