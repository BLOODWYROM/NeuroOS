"""Reproducible simulator benchmark; not a native OCR or model benchmark."""
import argparse
import json
import statistics
import time
from .backends import DemoBackend
from .memory import Memory
from .planners import DemoPlanner
from .runtime import Agent


def benchmark(repetitions: int):
    goals = ["Create a note: Benchmark note", "Calculate 12 * 8 + 5", "Enable focus mode"]
    results = []
    for goal in goals:
        timings, steps, success, perception = [], [], 0, []
        for _ in range(repetitions):
            memory = Memory(":memory:")
            agent = Agent(DemoBackend(),DemoPlanner(),memory)
            t = time.perf_counter()
            agent.start(goal)
            while agent.status == "running":
                agent.step()
                if agent.observation:
                    perception.append(agent.observation.latency_ms)
            timings.append((time.perf_counter()-t)*1000)
            success += agent.status == "completed"
            steps.append(agent.steps)
            memory.close()
        ordered=sorted(timings)
        results.append({"goal":goal,"trials":repetitions,"verified":success,
                        "median_total_ms":round(statistics.median(timings),2),
                        "p95_total_ms":round(ordered[min(len(ordered)-1, int(.95*len(ordered)))],2),
                        "mean_observation_ms":round(statistics.mean(perception),2),
                        "mean_steps":round(statistics.mean(steps),2)})
    return results


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions",type=int,default=10)
    args=parser.parse_args()
    if not 1<=args.repetitions<=100:
        parser.error("repetitions must be 1–100")
    print(json.dumps(benchmark(args.repetitions),indent=2))
