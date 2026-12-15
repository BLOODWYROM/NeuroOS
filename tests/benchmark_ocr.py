import time
import statistics

from perception.screen_capture import ScreenCapture
from perception.ocr_engine import OCREngine


image = ScreenCapture().capture()

ocr = OCREngine()

latencies = []

ocr.detect_text(image)

for i in range(5):

    start = time.perf_counter()

    results = ocr.detect_text(image)

    elapsed = time.perf_counter() - start

    latencies.append(elapsed)

    print(
        f"Trial {i + 1}: "
        f"{elapsed:.3f}s, "
        f"{len(results)} words"
    )

print("\n===== BENCHMARK =====")

print("Average latency:", statistics.mean(latencies))
print("Median latency:", statistics.median(latencies))
print("Minimum latency:", min(latencies))
print("Maximum latency:", max(latencies))

print(
    "OCR throughput:",
    1 / statistics.mean(latencies),
    "images/sec"
)
