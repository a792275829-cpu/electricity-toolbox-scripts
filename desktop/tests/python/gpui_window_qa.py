"""Exercise the real GPUI window with a temporary application home."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "logs/gpui-comparison/gpui-target/release/toolbox-gpui-pilot"


def sample(pid):
    lines = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss=,%cpu="], text=True).splitlines()
    processes = [line.split() for line in lines]
    children = [int(p) for p, parent, *_ in processes if int(parent) == pid]
    family = [r for r in processes if int(r[0]) in [pid, *children]]
    return children, sum(int(r[2]) for r in family) / 1024, sum(float(r[3]) for r in family)


def lifecycle():
    base = ROOT / "logs/gpui-comparison"
    with tempfile.TemporaryDirectory(prefix="window-fixture-", dir=base) as folder:
        result = subprocess.run([BINARY, ROOT, folder], env=dict(os.environ, TOOLBOX_QA_LIFECYCLE="1"),
                                stdout=subprocess.PIPE, text=True, timeout=25)
        assert result.returncode == 0 and "BACKGROUND_OK" in result.stdout
        print("Offline window close, XLSX readback and idle exit passed", flush=True)


def run(seconds):
    with tempfile.TemporaryDirectory(prefix="gpui-check-", dir="/tmp") as folder:
        env = dict(os.environ, TOOLBOX_WINDOW_QA="1")
        for key in ("TOOLBOX_UPDATE_HEALTH_FILE", "TOOLBOX_APP_BUNDLE", "TOOLBOX_APP_HOME"):
            env.pop(key, None)
        if seconds >= 300:
            env["TOOLBOX_QA_HIDDEN"] = "1"
            env["TOOLBOX_QA_SOAK"] = str(seconds)
        path = Path(folder) / "trace"
        start = time.monotonic()
        with path.open("w") as output:
            app = subprocess.Popen([BINARY, "--workspace", ROOT, folder], stdout=output, env=env)
            try:
                first = None
                while time.monotonic() - start < 30 and app.poll() is None:
                    trace = path.read_text()
                    if "PAGE " in trace and first is None:
                        first = time.monotonic() - start
                    if "READY" in trace:
                        break
                    time.sleep(.025)
                else:
                    raise RuntimeError(f"window did not finish navigation, status={app.poll()}")
                pages = [r.split() for r in trace.splitlines() if r.startswith("PAGE ")]
                for width in ("680", "1200"):
                    assert len({r[2] for r in pages if r[1] == width}) == 16
                end = time.monotonic() + seconds
                samples = []
                while time.monotonic() < end and app.poll() is None:
                    time.sleep(min(60 if seconds >= 300 else 5, seconds / 3, max(.01, end-time.monotonic())))
                    if app.poll() is not None:
                        break
                    children, rss, cpu = sample(app.pid)
                    samples.append((rss, cpu))
                    if seconds >= 300:
                        print(json.dumps(dict(elapsed_s=round(time.monotonic()-start), rss_mb=rss, cpu=cpu)), flush=True)
                if seconds >= 300:
                    assert app.wait(timeout=20) == 0 and "SOAK_OK" in path.read_text()
                    print(json.dumps(dict(samples=len(samples), first_rss=samples[0][0], last_rss=samples[-1][0],
                                          peak_rss=max(x[0] for x in samples), duration=seconds)))
                    return
                assert len(children) == 1 and app.poll() is None
                os.kill(children[0], signal.SIGKILL)
                assert app.wait(timeout=15) == 0 and "RECOVERED" in path.read_text()
                session = json.loads((Path(folder) / "data/.toolbox/desktop/session.json").read_text())
                assert session["bounds"][2] == 680
                check = subprocess.run([BINARY, "--workspace", ROOT, folder], timeout=15, text=True,
                                       env=dict(env, TOOLBOX_WINDOW_RESTORE="1"), stdout=subprocess.PIPE)
                assert check.returncode == 0 and "RESTORED" in check.stdout
                print(json.dumps(dict(restored=True, pages=len(pages), first_page_s=round(first, 3),
                                      max_two_frames_ms=max(int(r[3]) for r in pages),
                                      samples=len(samples), first_rss_mb=samples[0][0], last_rss_mb=samples[-1][0],
                                      peak_rss_mb=max(x[0] for x in samples),
                                      last_cpu=samples[-1][1], recovered=True)))
            finally:
                if app.poll() is None:
                    app.terminate()
                    app.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=12)
    args = parser.parse_args()
    lifecycle()
    run(max(3, args.seconds))
