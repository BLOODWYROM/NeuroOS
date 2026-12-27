"""End-to-end latency probe for an installed local Ollama model and Chromium."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from playwright.sync_api import expect, sync_playwright
from neuroos.server import make_server
from neuroos.operations import worker_status
from neuroos.work_store import WorkStore


def measure(page, store, prompt):
    page.locator("#objective").fill(prompt)
    duration = page.evaluate("""() => new Promise((resolve, reject) => {
      const detail = document.querySelector('#job-detail');
      const form = document.querySelector('#work-form');
      const prompt = document.querySelector('#objective').value;
      const timer = setTimeout(() => reject(new Error('No answer within 90s')), 90000);
      const obs = new MutationObserver(() => {
        if(detail.querySelector('h2')?.textContent !== prompt)return;
        const status = detail.querySelector('.job-status')?.textContent;
        if(['Failed','Blocked','Cancelled'].includes(status)){
          obs.disconnect();
          clearTimeout(timer);
          reject(new Error('Job ended with status ' + status));
          return;
        }
        if(detail.querySelector('.response')?.textContent?.trim()){
          obs.disconnect();
          requestAnimationFrame(() => {
            clearTimeout(timer);
            resolve(performance.now() - sentAt);
          });
        }
      });
      obs.observe(detail, {subtree:true, childList:true, characterData:true});
      const sentAt = performance.now();
      form.requestSubmit();
    })""")
    expect(page.locator("#job-detail .job-status")).to_have_text(
        re.compile(r"^(Answered|Tool outputs verified)$"), timeout=90000)
    job = store.get(store.list()[0]["id"])
    if job["goal"] != prompt or not job["output"] or job["status"] not in ("answered", "delivered"):
        raise AssertionError("No successful answer for the measured objective")
    if page.locator("#job-detail .response").text_content() != job["output"]:
        raise AssertionError("Visible answer diverged from the durable result")
    return round(duration, 1)


def check_burst(store):
    """Four independent producers on an isolated queue with two worker slots."""
    def submit(number):
        started = time.monotonic()
        j = store.create(f"Calculate {number} * 17", "auto", output_check="auto")
        while time.monotonic() - started < 15:
            job = store.get(j["id"])
            if job["status"] in ("queued", "running"):
                time.sleep(.01)
                continue
            expected = str(number * 17)
            receipts = [e for e in job["events"] if e["kind"] == "receipt"]
            if (job["status"] != "delivered" or job["rounds"] != 0 or len(receipts) != 1
                    or receipts[0]["result"]["value"] != expected
                    or not job["output"].endswith(" = " + expected)):
                raise AssertionError("Wrong, duplicated or incomplete calculation")
            return (time.monotonic() - started) * 1000
        raise AssertionError("Worker stopped draining the queue")

    with ThreadPoolExecutor(max_workers=4) as pool:
        durations = sorted(pool.map(submit, range(1, 41)))
    print(f"40 verified calculations, 4 producers (ms): median={statistics.median(durations):.1f}, "
          f"p95={durations[37]:.1f}", flush=True)


def run(model, port, samples):
    with tempfile.TemporaryDirectory() as root:
        server, controller = make_server(0, ":memory:", root)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        worker = subprocess.Popen([sys.executable, "-m", "neuroos", "worker", "--model", model,
                                   "--port", str(port), "--work-dir", root, "--concurrency", "2"])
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
                print("Server timings (ms)", store.metrics()["latency_ms"], flush=True)
                browser.close()
                if errors:
                    raise AssertionError(errors)
                check_burst(store)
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
