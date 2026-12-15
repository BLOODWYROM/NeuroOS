import time
import statistics

from perception.screen_capture import ScreenCapture
from perception.gui_detector import GUIDetector
from perception.advanced_gui_detector import AdvancedGUIDetector
from perception.perception_fusion import PerceptionFusion


image = ScreenCapture().capture()


def benchmark(name, function, trials=5):

    function(image)

    times = []

    for _ in range(trials):

        start = time.perf_counter()

        result = function(image)

        elapsed = time.perf_counter() - start

        times.append(elapsed)

    average = statistics.mean(times)

    print("\nModel:", name)

    print("Mean latency:", round(average, 4), "s")

    print(
        "Median latency:",
        round(statistics.median(times), 4),
        "s"
    )

    print("Throughput:", round(1 / average, 2), "images/sec")

    count = (
        len(result["elements"])
        if isinstance(result, dict)
        else len(result)
    )

    print("Candidates:", count)


benchmark(
    "Basic GUI detector",
    GUIDetector().detect
)

benchmark(
    "Advanced GUI detector",
    AdvancedGUIDetector().detect
)

benchmark(
    "Fused perception",
    PerceptionFusion().analyze
)
