"use strict";

/* Push-to-talk session: only a successful final transcript can authorize a
 * mission. No retries, ambient listening, or client-generated OS actions. */
class VoiceInput {
  constructor(Recognition, callbacks = {}, timeout = 20000) {
    this.Recognition = Recognition;
    this.callbacks = callbacks;
    this.timeout = timeout;
    this.session = null;
  }

  get active() { return this.session !== null; }
  get supported() { return typeof this.Recognition === "function"; }

  start({lang = "en-IN", execute = false} = {}) {
    if (this.active || !this.supported) return false;
    const s = {recognition: null, timer: null, final: "", hasInterim: false, aborted: false, execute};
    this.session = s;
    try {
      s.recognition = new this.Recognition();
      const r = s.recognition;
      r.lang = lang;
      r.continuous = false;
      r.interimResults = true;
      r.maxAlternatives = 1;
      const current = () => this.session === s && !s.aborted;
      r.onstart = () => {
        if (current()) this.callbacks.status?.("Listening… speak one command.");
      };
      r.onresult = event => {
        if (!current()) return;
        const final = [], interim = [];
        for (const result of Array.from(event.results || [])) {
          if (!result[0]) continue;
          (result.isFinal ? final : interim).push(result[0].transcript || "");
        }
        s.final = final.join(" ").trim();
        s.hasInterim = interim.some(part=>part.trim());
        this.callbacks.transcript?.([s.final, ...interim].filter(Boolean).join(" ").trim());
      };
      r.onerror = event => {
        if (!current()) return;
        const messages = {
          "not-allowed": "Microphone permission denied. Allow your browser to use the microphone and try again.",
          "service-not-allowed": "Speech recognition is unavailable. Try Chrome or use the typed goal.",
          "audio-capture": "No microphone available. Check your Mac microphone settings.",
          "network": "Speech recognition could not connect. Try again or type the command.",
          "no-speech": "No speech detected. Tap the microphone and try again.",
          "aborted": "Voice input cancelled."
        };
        this.finish(s, messages[event.error] || "Voice recognition failed. Try typing your command.", false);
      };
      r.onend = () => {
        if (!current()) return;
        const transcript = s.final.trim();
        if (!transcript || s.hasInterim) return this.finish(s, "No complete command heard. Try again.", false);
        if (transcript.length > 1100) return this.finish(s, "The voice command is too long. Try a shorter command.", false);
        this.finish(s, s.execute ? "Command heard. Dispatching…" : "Command heard. Review it and press Start.", true);
      };
      s.timer = setTimeout(() => {
        if (current()) this.cancel("Listening timed out. No command was executed.");
      }, this.timeout);
      this.callbacks.change?.(true);
      this.callbacks.status?.("Requesting microphone access…");
      r.start();
      return true;
    } catch (err) {
      this.finish(s, "Could not start the microphone. Check browser permissions or type instead.", false);
      return false;
    }
  }

  finish(s, message, accept) {
    if (this.session !== s) return;
    clearTimeout(s.timer);
    this.session = null;
    s.aborted = !accept;
    if (!accept) {
      try { s.recognition?.abort(); } catch (_) {}
    }
    this.callbacks.change?.(false);
    this.callbacks.status?.(message);
    if (accept) this.callbacks.complete?.(s.final, s.execute);
  }

  cancel(message = "Voice input cancelled. No command executed.") {
    if (this.session) this.finish(this.session, message, false);
  }
}

if (typeof module !== "undefined") module.exports = VoiceInput;
