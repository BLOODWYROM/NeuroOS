/* Browser-only deterministic simulator. No network requests or local OS access. */
(function () {
  "use strict";
  function arithmetic(input) {
    const tokens = input.match(/(?:\d+(?:\.\d*)?|\.\d+)|[()+*/-]/g) || [];
    if (!tokens.length || tokens.length > 80 || tokens.join("") !== input.replace(/\s/g, "")) throw Error("Enter a calculation using numbers, +, -, *, / and parentheses.");
    let index = 0;
    function primary(depth) {
      if (depth > 20) throw Error("Calculation is too deeply nested.");
      const token = tokens[index++];
      if (token === "+" || token === "-") return (token === "-" ? -1 : 1) * primary(depth + 1);
      if (token === "(") {
        const value = expression(depth + 1);
        if (tokens[index++] !== ")") throw Error("Missing closing parenthesis.");
        return value;
      }
      if (!token || !/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(token)) throw Error("Expected a number.");
      return Number(token);
    }
    function term(depth) {
      let value = primary(depth);
      while (tokens[index] === "*" || tokens[index] === "/") {
        const op = tokens[index++], rhs = primary(depth);
        if (op === "/" && rhs === 0) throw Error("Cannot divide by zero.");
        value = op === "*" ? value * rhs : value / rhs;
        if (!Number.isFinite(value) || Math.abs(value) > 1e15) throw Error("Result is too large.");
      }
      return value;
    }
    function expression(depth) {
      let value = term(depth);
      while (tokens[index] === "+" || tokens[index] === "-") {
        const op = tokens[index++], rhs = term(depth);
        value = op === "+" ? value + rhs : value - rhs;
        if (!Number.isFinite(value) || Math.abs(value) > 1e15) throw Error("Result is too large.");
      }
      return value;
    }
    const value = expression(0);
    if (index !== tokens.length || !Number.isFinite(value) || Math.abs(value) > 1e15) throw Error("Invalid calculation or result too large.");
    return String(Number(value.toPrecision(12)));
  }

  function plan(goal) {
    const text = String(goal).trim();
    if (!text || text.length > 300) throw Error("Enter a goal of up to 300 characters.");
    let match;
    if ((match = /^create a note:\s*(.+)$/is.exec(text))) {
      const note = match[1].trim();
      if (!note) throw Error("Write some text for the virtual note.");
      return { app: "Notes", label: "Virtual note", result: note, steps: ["Observed virtual workspace", "Planned a new note", "Created virtual note", "Verified note content"], type:"note" };
    }
    if ((match = /^calculate\s+(.+)$/i.exec(text))) {
      const result = arithmetic(match[1]);
      return { app: "Calculator", label: match[1] + " =", result, steps: ["Observed virtual workspace", "Planned arithmetic operation", "Calculated result", "Verified expression result"], type: "calculate" };
    }
    if ((match = /^(enable|disable) focus mode[.!]?$/i.exec(text))) {
      const on = match[1].toLowerCase() === "enable";
      return { app: "Focus", label: "Virtual system settings", result: on ? "Focus mode enabled" : "Focus mode disabled", focus: on, steps:["Observed virtual settings", "Planned focus change", "Updated sandbox setting", "Verified focus state"], type:"focus" };
    }
    throw Error("The browser sandbox supports notes, basic arithmetic and focus mode. Install the Mac companion for desktop apps and AI tasks.");
  }

  if (typeof module !== "undefined" && module.exports) { module.exports = { arithmetic, plan }; return; }
  const $ = (id) => document.getElementById(id);
  const form = $("mission-form"), goal = $("goal"), trace = $("trace"), result = $("virtual-result");
  let generation = 0;
  function row(message, error) {
    const li = document.createElement("li"), icon = document.createElement("span"), label = document.createElement("span");
    icon.className = "step-icon"; icon.textContent = error ? "!" : "✓";
    label.textContent = message; li.append(icon, label); if (error) li.className = "error"; trace.append(li);
  }
  function reset() {
    generation++; $("run").disabled = false; trace.replaceChildren();
    const li = document.createElement("li"); li.textContent = "Waiting for a goal"; trace.append(li);
    result.className = "virtual-result"; result.textContent = "Choose an example or enter one of the supported commands.";
    $("app-title").textContent = "Workspace"; $("virtual-label").textContent = "Ready for a mission";
    $("focus-status").textContent = "Focus off"; $("demo-message").textContent = "Simulated actions only — no desktop access.";
  }
  for (const button of document.querySelectorAll("[data-goal]")) button.addEventListener("click", () => { goal.value = button.dataset.goal; goal.focus(); });
  $("reset").addEventListener("click", reset);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const run = ++generation;
    trace.replaceChildren();
    let planned;
    try { planned = plan(goal.value); } catch (error) { row(error.message, true); $("demo-message").textContent = "No action executed."; return; }
    $("run").disabled = true;
    $("demo-message").textContent = "Executing in the browser sandbox…";
    for (const [index, step] of planned.steps.entries()) {
      await new Promise(resolve => setTimeout(resolve, 280));
      if (run !== generation) return;
      if (index === 2) {
        $("app-title").textContent = planned.app; $("virtual-label").textContent = planned.label;
        result.className = "virtual-result" + (planned.type === "calculate" ? " numeric" : "");
        result.textContent = planned.result;
        if (planned.type === "focus") $("focus-status").textContent = planned.focus ? "Focus on" : "Focus off";
      }
      row(step);
    }
    $("run").disabled = false; $("demo-message").textContent = "Mission verified in the virtual workspace.";
  });
  for (const button of document.querySelectorAll("[data-copy]")) button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($(button.dataset.copy).textContent);
      button.textContent = "Copied"; setTimeout(() => { button.textContent = "Copy"; }, 1800);
    } catch (_) {
      const selection = window.getSelection(), range = document.createRange();
      selection.removeAllRanges(); range.selectNodeContents($(button.dataset.copy)); selection.addRange(range);
      button.textContent = "Selected";
    }
  });
})();
