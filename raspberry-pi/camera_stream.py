"""MJPEG camera stream for Sesame (Pi Camera via picamera2).

Runs in an isolated low-priority subprocess (via CameraProcess) or standalone
so camera capture, encoding, and HTTP I/O never contend with servo PWM timing.
"""
import argparse
import ctypes
import io
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http import server
from pathlib import Path
from socketserver import ThreadingMixIn


class _FrameBuffer(io.BufferedIOBase):

    def __init__(self):
        self.frame = None
        self.count = 0
        self.cond = threading.Condition()

    def write(self, buf):
        with self.cond:
            self.frame = bytes(buf)
            self.count += 1
            self.cond.notify_all()
        return len(buf)


PAGE = (b"<html><head><title>Sesame</title></head>"
        b"<body style='margin:0;background:#000'>"
        b"<img src='/stream.mjpg' style='width:100%'></body></html>")


class _Handler(server.BaseHTTPRequestHandler):

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        elif self.path == "/stream.mjpg":
            buf = self.server.buffer
            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type",
                             "multipart/x-mixed-replace; boundary=FRAME")
            self.end_headers()

            seen = -1
            try:
                while self.server.running:
                    with buf.cond:
                        buf.cond.wait_for(
                            lambda: buf.count != seen or not self.server.running,
                            timeout=1.0)
                        if buf.count == seen or buf.frame is None:
                            continue
                        frame, seen = buf.frame, buf.count

                    self.wfile.write(b"--FRAME\r\n")
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(frame)))
                    self.end_headers()
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        else:
            self.send_error(404)


class _Server(ThreadingMixIn, server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "<pi-ip>"


class CameraStream:

    def __init__(self, width=640, height=480, fps=15, port=8080,
                 host="0.0.0.0", flip=False):
        if not (160 <= width <= 1920 and 120 <= height <= 1080):
            raise ValueError("Camera size out of range")
        if not 1 <= fps <= 30:
            raise ValueError("Camera fps must be 1-30")
        if not 1024 <= port <= 65535:
            raise ValueError("Camera port must be 1024-65535")

        self.width, self.height, self.fps = width, height, fps
        self.port, self.host, self.flip = port, host, flip
        self.buffer = _FrameBuffer()
        self.cam = None
        self.httpd = None
        self.thread = None

    def start(self):
        try:
            from picamera2 import Picamera2
            from picamera2.encoders import MJPEGEncoder
            from picamera2.outputs import FileOutput

            self.cam = Picamera2()

            options = {}
            if self.flip:
                from libcamera import Transform
                options["transform"] = Transform(hflip=True, vflip=True)

            config = self.cam.create_video_configuration(
                main={"size": (self.width, self.height)},
                controls={"FrameRate": self.fps},
                **options
            )
            self.cam.configure(config)
            self.cam.start_recording(MJPEGEncoder(), FileOutput(self.buffer))

            self.httpd = _Server((self.host, self.port), _Handler)
            self.httpd.buffer = self.buffer
            self.httpd.running = True

            self.thread = threading.Thread(
                target=self.httpd.serve_forever, daemon=True)
            self.thread.start()

        except Exception:
            self.stop()
            raise

        shown = _local_ip() if self.host == "0.0.0.0" else self.host
        print(f"Camera stream: http://{shown}:{self.port}/  "
              f"({self.width}x{self.height} @ {self.fps} fps; "
              f"no password, keep it on a trusted network)", flush=True)

    def stop(self):
        if self.httpd is not None:
            self.httpd.running = False
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None

        if self.cam is not None:
            try:
                self.cam.stop_recording()
            except Exception:
                pass
            try:
                self.cam.close()
            except Exception:
                pass
            self.cam = None


def _parse_cpus(spec):
    if not spec:
        return None
    cpus = {int(part.strip()) for part in spec.split(",") if part.strip()}
    return cpus or None


def _apply_low_priority(cpus=None, nice_value=15):
    """Demote this process before libcamera/picamera2 spawns worker threads."""
    if hasattr(os, "sched_setscheduler") and hasattr(os, "SCHED_OTHER"):
        try:
            os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
        except OSError:
            pass

    if cpus and hasattr(os, "sched_setaffinity"):
        try:
            os.sched_setaffinity(0, cpus)
        except OSError as error:
            print(f"Camera CPU affinity note: {error}", file=sys.stderr)

    if nice_value and hasattr(os, "nice"):
        try:
            os.nice(nice_value)
        except OSError as error:
            print(f"Camera nice note: {error}", file=sys.stderr)


def _bind_parent_death(parent_pid):
    """Ensure the camera child exits automatically if the parent dies."""
    if not parent_pid or not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL("libc.so.6")
        PR_SET_PDEATHSIG = 1
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
        if os.getppid() != parent_pid:
            raise SystemExit(0)
    except OSError:
        pass


class CameraProcess:
    """Runs CameraStream in an isolated, low-priority subprocess pinned away
    from the servo PWM CPU core so video never induces servo jitter."""

    def __init__(self, width=640, height=480, fps=15, port=8080,
                 host="0.0.0.0", flip=False, cpus=None, nice=15):
        if not (160 <= width <= 1920 and 120 <= height <= 1080):
            raise ValueError("Camera size out of range")
        if not 1 <= fps <= 30:
            raise ValueError("Camera fps must be 1-30")
        if not 1024 <= port <= 65535:
            raise ValueError("Camera port must be 1024-65535")

        self.width, self.height, self.fps = width, height, fps
        self.port, self.host, self.flip = port, host, flip
        self.nice = nice
        if cpus is None:
            count = os.cpu_count() or 1
            cpus = list(range(count - 1)) if count >= 2 else []
        self.cpus = list(cpus)
        self.proc = None
        self._reader = None

    def start(self, timeout=8.0):
        cmd = [
            sys.executable, "-u", str(Path(__file__).resolve()),
            "--width", str(self.width),
            "--height", str(self.height),
            "--fps", str(self.fps),
            "--port", str(self.port),
            "--host", str(self.host),
            "--nice", str(self.nice),
            "--parent-pid", str(os.getpid()),
        ]
        if self.flip:
            cmd.append("--flip")
        if self.cpus:
            cmd.extend(["--cpus", ",".join(str(c) for c in self.cpus)])

        ready = threading.Event()
        lines = []

        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        def _drain():
            try:
                for line in self.proc.stdout:
                    text = line.rstrip()
                    lines.append(text)
                    if text.startswith("Camera stream:"):
                        print(text, flush=True)
                        ready.set()
            except Exception:
                pass
            finally:
                ready.set()

        self._reader = threading.Thread(target=_drain, daemon=True)
        self._reader.start()

        ready.wait(timeout=timeout)
        if self.proc.poll() is not None:
            detail = " | ".join(lines[-5:]) if lines else f"exit code {self.proc.returncode}"
            self.stop()
            raise RuntimeError(f"Camera subprocess failed: {detail}")

        if self.cpus:
            cpu_str = ",".join(str(c) for c in self.cpus)
            print(f"Camera isolated in subprocess (CPUs {cpu_str}, nice +{self.nice})")

    def stop(self):
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=1.0)
        finally:
            if self.proc.stdout is not None:
                try:
                    self.proc.stdout.close()
                except Exception:
                    pass
            self.proc = None


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--flip", action="store_true")
    parser.add_argument("--cpus", default="", help="comma-separated CPU cores")
    parser.add_argument("--nice", type=int, default=0)
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()

    _bind_parent_death(args.parent_pid)
    _apply_low_priority(_parse_cpus(args.cpus), args.nice)

    def _on_signal(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGHUP, _on_signal)

    stream = CameraStream(
        args.width, args.height, args.fps,
        args.port, args.host, args.flip,
    )
    stream.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stream.stop()


if __name__ == "__main__":
    _main()
