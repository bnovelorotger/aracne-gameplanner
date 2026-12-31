"use strict";
(() => {
  const page = document.querySelector("main")?.dataset.page;
  const button = document.getElementById("action");
  const status = document.getElementById("status");
  const pinForm = document.getElementById("pin-form");

  // The invitation travels in the URL fragment, which browsers never send to the server.
  // Read it once and remove it from the address bar and history.
  let invite = "";
  if (page === "enroll" && location.hash.length > 1) {
    invite = decodeURIComponent(location.hash.slice(1));
    history.replaceState(null, "", location.pathname);
  }

  const show = (message, kind = "") => {
    status.textContent = message;
    status.className = "status" + (kind ? " " + kind : "");
  };
  const toBytes = (value) => {
    const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
    return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
  };
  const toText = (buffer) => {
    let binary = "";
    for (const byte of new Uint8Array(buffer)) binary += String.fromCharCode(byte);
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  };
  const post = async (path, body) => {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw new Error(result?.detail || "Request failed. Try again.");
    return result;
  };
  const safeNext = () => {
    const next = new URLSearchParams(location.search).get("next") || "";
    return next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/auth/") ? next : "/draft/preparation";
  };
  const failed = (error) => {
    if (error?.name === "NotAllowedError") return "The passkey request was cancelled or timed out.";
    if (error?.name === "InvalidStateError") return "This device already has a Nexus passkey. Sign in instead.";
    if (error?.name === "SecurityError") return "Open Nexus from its HTTPS address to use passkeys.";
    return error?.message || "Passkey verification failed. Try again.";
  };

  async function enroll() {
    if (!invite) throw new Error("Open the complete invitation link created on the Nexus computer.");
    const { ceremony, options } = await post("/auth/register/options", { invite });
    options.challenge = toBytes(options.challenge);
    options.user.id = toBytes(options.user.id);
    options.excludeCredentials = (options.excludeCredentials || []).map((c) => ({ ...c, id: toBytes(c.id) }));
    const credential = await navigator.credentials.create({ publicKey: options });
    const response = credential.response;
    const result = await post("/auth/register/verify", {
      ceremony,
      credential: {
        id: credential.id,
        rawId: toText(credential.rawId),
        type: credential.type,
        authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
        clientExtensionResults: credential.getClientExtensionResults(),
        response: {
          clientDataJSON: toText(response.clientDataJSON),
          attestationObject: toText(response.attestationObject),
          transports: typeof response.getTransports === "function" ? response.getTransports() : [],
        },
      },
    });
    invite = "";
    show(`Passkey registered for "${result.label}". You can now sign in.`, "ok");
    button.textContent = "Sign in";
    button.onclick = () => location.assign("/auth/login");
  }

  async function login() {
    const { ceremony, options } = await post("/auth/login/options", {});
    options.challenge = toBytes(options.challenge);
    options.allowCredentials = (options.allowCredentials || []).map((c) => ({ ...c, id: toBytes(c.id) }));
    const credential = await navigator.credentials.get({ publicKey: options });
    const response = credential.response;
    const result = await post("/auth/login/verify", {
      ceremony,
      next: safeNext(),
      credential: {
        id: credential.id,
        rawId: toText(credential.rawId),
        type: credential.type,
        authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
        clientExtensionResults: credential.getClientExtensionResults(),
        response: {
          clientDataJSON: toText(response.clientDataJSON),
          authenticatorData: toText(response.authenticatorData),
          signature: toText(response.signature),
          userHandle: response.userHandle ? toText(response.userHandle) : null,
        },
      },
    });
    show("Signed in. Opening Nexus…", "ok");
    location.replace(result.next);
  }

  if (!status) return;
  if (pinForm) {
    pinForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = document.getElementById("pin");
      const submit = pinForm.querySelector("button[type=submit]");
      submit.disabled = true;
      show("Checking PIN…");
      try {
        const result = await post("/auth/pin", { pin: input.value, next: safeNext() });
        show("Signed in. Opening Nexus…", "ok");
        location.replace(result.next);
      } catch (error) {
        show(error?.message || "PIN sign-in failed. Try again.", "error");
      } finally {
        input.value = "";
        submit.disabled = false;
      }
    });
  }
  if (!button) {
    // Passkey sign-in is hidden while the owner uses the demo PIN.
  } else if (!window.PublicKeyCredential || !navigator.credentials) {
    button.disabled = true;
    show("This browser does not support passkeys. PIN sign-in is still available.", "error");
  } else {
    button.onclick = async () => {
      button.disabled = true;
      show(page === "enroll" ? "Follow your device prompt…" : "Confirm with your device…");
      try {
        await (page === "enroll" ? enroll() : login());
      } catch (error) {
        show(failed(error), "error");
      } finally {
        button.disabled = false;
      }
    };
  }
  if (new URLSearchParams(location.search).has("signed_out")) show("You have signed out.");
})();
