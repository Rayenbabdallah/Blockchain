"""Measure throughput, latency by Fabric phase, and storage for both releases under load.

Each level runs complete handoffs concurrently from one gateway connection per person. The
sequential replay alone cannot separate contract cost from the orderer's 2 s batch window,
because one transaction at a time always waits for the batch timer.
"""

import argparse
import json
import subprocess
from pathlib import Path

from network import NETWORK, ROOT, go_env, run
from security import TOOL

LEVELS = ((1, 5), (4, 8), (8, 16), (16, 32))


def bench(channel, api, concurrency, cases):
    command = [str(TOOL), "-network", str(NETWORK), "-channel", channel, "-api", api,
               "-cases", str(cases), "-concurrency", str(concurrency), "-prefix", f"LOAD{api.upper()}",
               "-image", str(ROOT / "fixtures" / "evidence.img"), "-notes", str(ROOT / "fixtures" / "checklist.json"),
               "bench"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pre-channel", default="custody-before")
    parser.add_argument("--post-channel", default="custody-post")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "performance.json")
    args = parser.parse_args()
    run("go", "build", "-mod=mod", "-buildvcs=false", "-trimpath", "-o", TOOL, ".", cwd=ROOT / "client", env=go_env())
    report = {"channels": {"pre": args.pre_channel, "post": args.post_channel}, "levels": []}
    for concurrency, cases in LEVELS:
        level = {"concurrency": concurrency, "cases": cases}
        for release, channel in (("pre", args.pre_channel), ("post", args.post_channel)):
            level[release] = bench(channel, release, concurrency, cases)
            measured = level[release]
            print(f"{release:4} c={concurrency:2} handoffs={measured['completedHandoffs']}/{cases} "
                  f"tps={measured['throughputTps']} median={measured['latencyMs']['commitMs']['median']} ms "
                  f"tx/block={measured['transactionsPerBlock']} failures={len(measured['failures'] or [])}", flush=True)
        report["levels"].append(level)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
