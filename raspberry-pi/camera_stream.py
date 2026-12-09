"""MJPEG camera stream for Sesame (Pi Camera via picamera2).

Runs in background threads. A failure here must never affect the servos.
"""
import io
import socket
import threading
import time
from http import server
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
              f"no password, keep it on a trusted network)")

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


if __name__ == "__main__":
    stream = CameraStream()
    stream.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stream.stop()
