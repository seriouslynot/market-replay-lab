"""Local browser workbench for historical Nasdaq ITCH and Java trading acceptance."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

from opening_replay import ItchArchive, SPEC, replay
from stock_acceptance import NS, SOURCE, file_hash, run_trading, time_ns

HERE = Path(__file__).resolve().parent
ARCHIVE = re.compile(r"(?:S(\d{6})-v50\.txt|(\d{8})\.NASDAQ_ITCH50)\.gz\Z")
ARTIFACTS = {
    "opening/opening-replay.html": ("盘口回放", "text/html; charset=utf-8"),
    "opening/report.json": ("行情报告", "application/json"),
    "opening/trades.csv": ("窗口成交 CSV", "text/csv"),
    "shadow/report.json": ("真实订单流验收报告", "application/json"),
    "shadow.log": ("撮合运行日志", "text/plain; charset=utf-8"),
    "matching/report.json": ("Java 验收报告", "application/json"),
    "matching/engine.log": ("Java 撮合与账本日志", "text/plain; charset=utf-8"),
    "matching/app-first.log": ("Java 应用日志", "text/plain; charset=utf-8"),
    "export/summary.json": ("全天导出报告", "application/json"),
    "export/trades.csv": ("全天成交 CSV", "text/csv"),
    "export/run.log": ("导出运行日志", "text/plain; charset=utf-8"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    staged.replace(path)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def file_date(name):
    match = ARCHIVE.fullmatch(name)
    if not match:
        return None
    try:
        return datetime.strptime(match[1] or match[2], "%m%d%y" if match[1] else "%m%d%Y").date().isoformat()
    except ValueError:
        return None


class Workbench:
    def __init__(self, inputs, runs, java, classes, jar, decoder=None, engine_jar=None, engine_revision="unrecorded"):
        self.inputs = inputs
        self.runs = runs
        self.java = java
        self.classes = classes
        self.jar = jar
        self.decoder = decoder
        self.engine_jar = engine_jar
        self.engine_revision = engine_revision
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.jobs = {}
        self.active = None
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.runs.mkdir(parents=True, exist_ok=True)
        for receipt in self.runs.glob("*/job.json"):
            if not re.fullmatch(r"[a-f0-9]{16}", receipt.parent.name):
                continue
            try:
                job = read_json(receipt)
                if job.get("id") != receipt.parent.name:
                    continue
                if job["state"] == "running":
                    job.update(state="error", phase="工作台已重启，需重新运行")
                    save_json(receipt, job)
                self.jobs[job["id"]] = job
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def archives(self):
        found = {}
        for folder in self.inputs:
            for path in folder.glob("*.gz"):
                date = file_date(path.name)
                try:
                    if not date or path.is_symlink() or not path.is_file():
                        continue
                    info = path.stat()
                    with path.open("rb") as stream:
                        if stream.read(2) != b"\x1f\x8b":
                            continue
                    identity = str(path)
                    found[identity] = {"id": identity, "name": path.name, "date": date, "size": info.st_size}
                except OSError:
                    continue
        return sorted(found.values(), key=lambda row: (row["date"], row["name"]), reverse=True)

    def status(self):
        with self.lock:
            recent = sorted(self.jobs.values(), key=lambda job: job["created"], reverse=True)[:30]
            jobs = [{**job, "files": [name for name in ARTIFACTS
                     if (self.run_directory(job["id"]) / name).is_file()]} for job in recent]
            return {"archives": self.archives(), "inputs": list(map(str, self.inputs)), "jobs": jobs,
                    "matching": bool(self.jar and self.jar.is_file()),
                    "shadow": bool(self.engine_jar and self.engine_jar.is_file()), "token": self.token}

    def start(self, request):
        if not isinstance(request, dict):
            raise ValueError("请求格式错误")
        source = next((row for row in self.archives() if row["id"] == request.get("archive")), None)
        if source is None:
            raise ValueError("请选择下载目录中有效的 Nasdaq ITCH 5.0 文件")
        mode = request.get("mode")
        if mode not in ("shadow", "linked", "opening", "export"):
            raise ValueError("运行模式无效")
        if mode == "shadow" and not (self.engine_jar and self.engine_jar.is_file()):
            raise ValueError("需要指定 java-trading-system 的 engine-core.jar")
        if mode == "linked" and not (self.jar and self.jar.is_file()):
            raise ValueError("需要指定 java-trading-system 的 Boot JAR")
        if mode != "export":
            symbol = str(request.get("symbol", "")).strip().upper()
            if not re.fullmatch(r"[A-Z0-9.]{1,8}", symbol):
                raise ValueError("股票代码必须是 1 至 8 位字母、数字或点")
            try:
                begin, finish = (str(request.get(key, "")) for key in ("start", "end"))
                start, end = time_ns(begin), time_ns(finish)
            except ValueError as ex:
                raise ValueError("请输入纽约时间，格式为 HH:MM:SS") from ex
            if not 0 < end - start <= 600 * NS or start % NS or end % NS:
                raise ValueError("窗口须介于 1 秒和 10 分钟之间，并以整秒为边界")
        else:
            symbol, begin, finish = "", "", ""
        with self.lock:
            if self.active is not None:
                raise RuntimeError("已有任务运行中")
            identity = secrets.token_hex(8)
            job = dict(id=identity, mode=mode, archive=source["name"], date=source["date"],
                       symbol=symbol, start=begin, end=finish, created=stamp(), state="running",
                       phase="正在准备本地数据", market=None, matching=None)
            self.run_directory(identity).mkdir()
            save_json(self.run_directory(identity) / "job.json", job)
            self.jobs[identity] = job
            self.active = identity
            self.worker.submit(self.run, job, Path(source["id"]))
            return job

    def run_directory(self, identity):
        return self.runs / identity

    def change(self, job, **values):
        with self.lock:
            saved = {**self.jobs[job["id"]], **values, "updated": stamp()}
            save_json(self.run_directory(job["id"]) / "job.json", saved)
            self.jobs[job["id"]] = saved
            if saved["state"] != "running":
                self.active = None

    def run(self, job, source):
        began = time.monotonic()
        dest = self.run_directory(job["id"])
        try:
            if job["mode"] == "export":
                self.export(job, source, dest)
            elif job["mode"] == "shadow":
                self.shadow(job, source, dest)
            else:
                self.opening(job, source, dest)
            self.change(job, state="done", phase="运行完成", elapsed=round(time.monotonic() - began, 2))
        except Exception as error:
            self.change(job, state="error", phase=str(error)[-1200:], elapsed=round(time.monotonic() - began, 2))

    def shadow(self, job, source, dest):
        self.change(job, phase="正在将真实 ITCH 挂单和变更送进 Java 撮合核心")
        target = dest / "shadow"
        classpath = os.pathsep.join((str(self.classes), str(self.engine_jar)))
        with (dest / "shadow.log").open("wb") as log:
            completed = subprocess.run(
                [self.java, "-Xmx2g", "-cp", classpath, "ItchShadow", str(source), job["symbol"],
                 job["end"], str(target), "1", self.engine_revision, "reference", job["start"]],
                stdout=log, stderr=subprocess.STDOUT)
        report = target / "report.json"
        if not report.is_file():
            raise RuntimeError("撮合未生成报告，查看运行日志")
        result = read_json(report)
        counts = result["counts"]
        self.change(job, shadow={"status": result["status"], "counts": counts,
                                 "coverage": result["displayed_execution_coverage"],
                                 "first_difference": result["first_difference"]})
        if completed.returncode:
            raise RuntimeError(f"真实订单流验收 {result['status']}，查看报告")

    def export(self, job, source, dest):
        self.change(job, phase="扫描全天 ITCH 并写入成交 CSV")
        # The runner creates its output directory before reading the archive.
        target = dest / "export"
        mode = ["shardedRapidgzip", self.decoder, "6", "3"] if self.decoder else ["pipeline"]
        with (dest / "export.log").open("wb") as log:
            completed = subprocess.run([self.java, "-Xms1g", "-Xmx4g", "-cp", str(self.classes),
                                        "ItchTradeExport", str(source), str(target), *mode],
                                       stdout=log, stderr=subprocess.STDOUT)
        target.mkdir(exist_ok=True)
        (dest / "export.log").replace(target / "run.log")
        if completed.returncode:
            raise RuntimeError("全天导出失败，查看运行日志")
        result = read_json(target / "summary.json")
        self.change(job, market={key: result[key] for key in ("frames", "print_rows", "csv_bytes", "wall_ns")})

    def opening(self, job, source, dest):
        self.change(job, phase="校验原始文件并预热公开盘口")
        target = dest / "opening"
        target.mkdir()
        start, end = time_ns(job["start"]), time_ns(job["end"])
        manifest = {"mode": "historical_itch", "venue": "Nasdaq Stock Market", "protocol": "TotalView-ITCH 5.0",
                    "spec": SPEC, "url": SOURCE + quote(source.name), "date": job["date"],
                    "time_zone": "America/New_York", "symbol": job["symbol"],
                    "window_et": [job["start"], job["end"]], "compressed_bytes": source.stat().st_size,
                    "sha256": file_hash(source), "verified_scope": "window reached from file start"}
        save_json(target / "manifest.json", manifest)
        preferences = SimpleNamespace(output=target, symbol=job["symbol"], start=job["start"], end=job["end"])
        try:
            result = replay(ItchArchive(source, self.classes, self.java), preferences, manifest, start, end)
        except ValueError as error:
            result = {"status": "DATA_GAP", "source": manifest, "reason": str(error)}
        save_json(target / "report.json", result)
        if result["status"] != "PASS":
            raise RuntimeError(f"行情校验 {result['status']}，查看行情报告")
        self.change(job, market={"events": result["export"]["effective_events"],
                                 "cross": result.get("opening_second"), **result["summary"]["totals"]})
        if job["mode"] == "linked":
            self.matching(job, target, dest, start, end)

    def matching(self, job, opening, dest, start, end):
        self.change(job, phase="启动 Java 验收，执行撮合、账本和日志恢复")
        target = dest / "matching"
        target.mkdir()
        sample_start = max(start, end - 10 * NS)
        with (opening / "events.jsonl").open(encoding="utf-8") as tape:
            events = [event for line in tape if (event := json.loads(line))["event_ns_et"] >= sample_start]
        options = SimpleNamespace(java=self.java, boot_jar=self.jar, symbol=job["symbol"],
                                  output=target, scenarios=8, speed=Decimal(10))
        result, performance = run_trading(options, events, sample_start)
        save_json(target / "report.json", {"mode": "market-derived-synthetic", "source": job["archive"],
                                          "sample_start_ns_et": sample_start, "result": result,
                                          "performance": performance})
        evidence = result.get("evidence", {})
        scenarios = evidence.get("scenarios", [])
        self.change(job, matching={"status": result["status"], "scenarios": result["counts"]["PASS"],
                                   "recovery": evidence.get("reopened_same_journal", False),
                                   "fills": [fill for case in scenarios[:1] for fill in case["fills"]]})
        if result["status"] != "PASS":
            raise RuntimeError(f"Java 验收 {result['status']}，查看验收报告")


def handler_for(work):
    class Handler(BaseHTTPRequestHandler):
        def trusted_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def send_json(self, data, status=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def serve_file(self, path, content_type, download=False):
            if not path.is_file():
                self.send_error(404)
                return
            with path.open("rb") as source:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(path.stat().st_size))
                self.send_header("X-Content-Type-Options", "nosniff")
                if content_type.startswith("text/html"):
                    self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'self'")
                if download:
                    self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
                self.end_headers()
                try:
                    shutil.copyfileobj(source, self.wfile, 256 * 1024)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_GET(self):
            if not self.trusted_host():
                self.send_error(403)
                return
            path = urlsplit(self.path).path
            if path == "/":
                self.serve_file(HERE / "workbench.html", "text/html; charset=utf-8")
            elif path == "/api/state":
                self.send_json({**work.status(), "artifacts": {key: item[0] for key, item in ARTIFACTS.items()}})
            elif (match := re.fullmatch(r"/runs/([a-f0-9]{16})/(.+)", path)) and match[2] in ARTIFACTS:
                identity, key = match.groups()
                if identity not in work.jobs:
                    self.send_error(404)
                    return
                self.serve_file(work.run_directory(identity) / key, ARTIFACTS[key][1], key.endswith(".csv"))
            else:
                self.send_error(404)

        def do_POST(self):
            if (not self.trusted_host() or self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}"
                    or self.headers.get("X-Workbench-Token") != work.token):
                self.send_error(403)
                return
            if self.path != "/api/run":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    raise ValueError("请求大小不正确")
                return self.send_json(work.start(json.loads(self.rfile.read(size))), 202)
            except (ValueError, UnicodeError) as error:
                self.send_json({"error": str(error)}, 400)
            except RuntimeError as error:
                self.send_json({"error": str(error)}, 409)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, action="append", help="Select archives from this directory")
    parser.add_argument("--runs", type=Path, default=Path("data/workbench"))
    parser.add_argument("--boot-jar", type=Path, help="Executable JAR from java-trading-system :app:bootJar")
    parser.add_argument("--engine-jar", type=Path, help="Core JAR from java-trading-system :engine-core:jar")
    parser.add_argument("--engine-revision", default="unrecorded", help="Revision used to build --engine-jar")
    parser.add_argument("--java-home", type=Path, default=os.getenv("JAVA_HOME"))
    parser.add_argument("--rapidgzip", help="Optional executable for the 6/3 parallel archive export")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    runs = args.runs.resolve()
    classes = runs / ".classes"
    classes.mkdir(parents=True, exist_ok=True)
    java_bin = args.java_home.expanduser().resolve() / "bin" if args.java_home else None
    java = str(java_bin / "java") if java_bin else "java"
    javac = str(java_bin / "javac") if java_bin else "javac"
    sources = ("ItchHistory", "ItchWindow", "ItchTradeExport", "ItchTradeShards")
    subprocess.run([javac, "-d", str(classes), *(str(HERE / f"{name}.java") for name in sources)], check=True)
    engine_jar = args.engine_jar.expanduser().resolve() if args.engine_jar else None
    if engine_jar is not None:
        subprocess.run([javac, "-cp", os.pathsep.join((str(classes), str(engine_jar))), "-d", str(classes),
                        str(HERE / "ItchHistory.java"), str(HERE / "ItchShadow.java")], check=True)
    inputs = [path.expanduser().resolve() for path in args.input_dir or [Path.home() / "Downloads"]]
    work = Workbench(inputs, runs, java, classes, args.boot_jar.expanduser().resolve() if args.boot_jar else None,
                     args.rapidgzip, engine_jar, args.engine_revision)
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(work)) as server:
            print(f"ITCH workbench at http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        work.worker.shutdown()


if __name__ == "__main__":
    main()
