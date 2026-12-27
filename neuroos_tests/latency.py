"""End-to-end latency probe for an installed local Ollama model and Chromium."""
import argparse
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from playwright.sync_api import sync_playwright
from neuroos.server import make_server
from neuroos.operations import worker_status
from neuroos.work_store import WorkStore


def measure(page, store, prompt):
    page.locator("#objective").fill(prompt)
    page.evaluate("""() => {
      const detail = document.querySelector('#job-detail');
      const form = document.querySelector('#work-form');
      window.firstText = null;
      const obs = new MutationObserver(() => {
        const text = detail.querySelector('.response')?.textContent;
        if (detail.querySelector('h2')?.textContent === window.promptUnderTest && text?.trim()) {
          obs.disconnect();
          requestAnimationFrame(() => window.firstText = performance.now() - window.sentAt);
        }
      });
      window.promptUnderTest = document.querySelector('#objective').value;
      obs.observe(detail, {subtree:true, childList:true, characterData:true});
      window.sentAt = performance.now();
      form.requestSubmit();
    }""")
    page.wait_for_function("window.firstText !== null", timeout=90000)
    duration = round(page.evaluate("window.firstText"), 1)
    page.wait_for_function("""() => ['Answered', 'Tool outputs verified'].includes(
        document.querySelector('#job-detail .job-status')?.textContent)""", timeout=90000)
    job = store.get(store.list()[0]["id"])
    if job["goal"] != prompt or not job["output"] or job["status"] not in ("answered", "delivered"):
        raise AssertionError("No successful answer for the measured objective")
    if page.locator("#job-detail .response").text_content() != job["output"]:
        raise AssertionError("Visible answer diverged from the durable result")
    return duration


def run(model, port, samples):
    with tempfile.TemporaryDirectory() as root:
        server, controller = make_server(0, ":memory:", root)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        worker = subprocess.Popen([sys.executable, "-m", "neuroos", "worker", "--model", model,
                                   "--port", str(port), "--work-dir", root])
        try:
            store = WorkStore(root)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.getenv("FLOKI_CHROMIUM"))
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                for _ in range(150):
                    if worker_status(root)["state"] == "online":
                        break
                    if worker.poll() is not None:
                        raise RuntimeError("Worker exited")
                    time.sleep(.1)
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                results = []
                for index in range(samples + 1):
                    page.locator("#direct-chat").evaluate("e=>{if(!e.checked)e.click()}")
                    results.append(measure(page, store, f"Give one short fact about the number {index + 10}."))
                print(f"Submit to first text frame (ms), {model}: first={results[0]}, warm={results[1:]}, "
                      f"warm median={statistics.median(results[1:])}", flush=True)
                times = [measure(page, store, f"Calculate {i+30} * 7") for i in range(3)]
                job = store.get(store.list()[0]["id"])
                if job["status"] != "delivered" or job["rounds"] or "224" not in job["output"]:
                    raise AssertionError("Arithmetic did not use verified local execution")
                print(f"Submit to verified calculation frame (ms): {times}", flush=True)
                browser.close()
                if errors:
                    raise AssertionError(errors)
        finally:
            worker.terminate()
            worker.wait(timeout=15)
            server.shutdown()
            server.server_close()
            thread.join()
            controller.memory.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--samples", type=int, default=5, choices=range(1, 51))
    cli = parser.parse_args()
    run(cli.model, 11434, cli.samples)
