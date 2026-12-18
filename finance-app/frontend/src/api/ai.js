/**
 * ai.js
 * Calls for the "Ask MorTrack" assistant. All endpoints require a JWT.
 */

import { onUnauthorized } from "../context/AuthContext.jsx";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function request(path, { method = "GET", body } = {}) {
  const token = localStorage.getItem("token");
  const res = await fetch(`${API_URL}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    onUnauthorized();
    throw new Error("Session expired");
  }
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") message = data.detail;
    } catch {
      // ignore
    }
    throw new Error(message);
  }
  return res.json();
}

/** messages: [{ role: "user" | "assistant", content: string }] */
export function askAssistant(messages) {
  return request("/ai/chat", { method: "POST", body: { messages } });
}

export function getAssistantStatus() {
  return request("/ai/status");
}
