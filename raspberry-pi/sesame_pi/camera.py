"""One camera producer, latest-JPEG buffering, and bounded browser streams."""
from io import BufferedIOBase, BytesIO
import logging
import threading
import time

log = logging.getLogger(__name__)


class CameraUnavailable(RuntimeError):
    pass


class CameraBusy(RuntimeError):
    pass


class Picamera2Backend:
    """Camera adapter: start(output, width, height, fps, index), then close()."""
    def __init__(self):
        self.device = None
        self.recording = False

    def start(self, output, width, height, fps, index):
        try:
            from picamera2 import Picamera2
            from picamera2.encoders import JpegEncoder
            from picamera2.outputs import FileOutput
        except ImportError as exc:
            raise CameraUnavailable("Install python3-picamera2 with apt and use a --system-site-packages venv") from exc
        self.device = Picamera2(index)
        configuration = self.device.create_video_configuration(
            main={"size": (width, height), "format": "RGB888"},
            controls={"FrameRate": fps}, buffer_count=4,
        )
        self.device.configure(configuration)
        self.device.start_recording(JpegEncoder(num_threads=2, q=75), FileOutput(output))
        self.recording = True

    def close(self):
        if self.device is not None:
            try:
                if self.recording:
                    self.device.stop_recording()
            finally:
                self.device.close()
                self.device = None
                self.recording = False


class TestPatternBackend:
    def __init__(self):
        self.stop_event = threading.Event()
        self.thread = None

    def start(self, output, width, height, fps, index):
        self.thread = threading.Thread(target=self._run, args=(output, width, height, fps),
                                       name="sesame-camera", daemon=True)
        self.thread.start()

    def _run(self, output, width, height, fps):
        from PIL import Image, ImageDraw

        try:
            number = 0
            while not self.stop_event.is_set():
                image = Image.new("RGB", (width, height), "#142923")
                draw = ImageDraw.Draw(image)
                step = max(20, width // 16)
                for x in range(0, width, step):
                    draw.line((x, 0, x, height), fill="#29483b")
                for y in range(0, height, step):
                    draw.line((0, y, width, y), fill="#29483b")
                x = number * 6 % max(1, width - 50)
                draw.rectangle((x, height // 2, x + 40, height // 2 + 40), fill="#b6de8b")
                draw.text((16, 16), "SIMULATED CAMERA - NO REAL VIDEO", fill="white")
                draw.text((16, 36), time.strftime("%H:%M:%S") + f"  Frame {number}", fill="white")
                data = BytesIO()
                image.save(data, format="JPEG", quality=75)
                output.write(data.getvalue())
                number += 1
                self.stop_event.wait(1 / fps)
        except Exception:
            output.finish()
            log.exception("Simulated camera failed")

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)


class LatestFrame(BufferedIOBase):
    def __init__(self):
        super().__init__()
        self.cv = threading.Condition()
        self.frame = None
        self.sequence = 0
        self.updated = None
        self.finished = False

    def writable(self):
        return True

    def write(self, data):
        # Picamera2 FileOutput calls write once per complete encoded JPEG.
        data = bytes(data)
        if len(data) > 4 * 1024 * 1024 or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            return len(data)
        with self.cv:
            if not self.finished:
                self.frame = data
                self.sequence += 1
                self.updated = time.monotonic()
                self.cv.notify_all()
        return len(data)

    def wait(self, after=0, timeout=3):
        with self.cv:
            self.cv.wait_for(lambda: self.finished or self.sequence > after, timeout)
            if (self.finished or self.frame is None or self.sequence <= after
                    or time.monotonic() - self.updated > 3):
                raise CameraUnavailable("Camera frames are unavailable; check the camera connection")
            return self.sequence, self.frame

    def finish(self):
        with self.cv:
            self.finished = True
            self.cv.notify_all()


class Camera:
    MAX_VIEWERS = 2  # Leave HTTP workers available for stop and status requests.

    def __init__(self, enabled=False, simulation=False, width=640, height=480, fps=15, index=0, backend=None):
        if type(width) is not int or type(height) is not int or not (160 <= width <= 1920 and 120 <= height <= 1080):
            raise ValueError("Camera size must be between 160x120 and 1920x1080")
        if width % 2 or height % 2 or type(fps) is not int or not 1 <= fps <= 30:
            raise ValueError("Camera dimensions must be even; FPS must be 1 to 30")
        if type(index) is not int or not 0 <= index <= 7:
            raise ValueError("Camera index must be 0 to 7")
        self.enabled, self.simulation = enabled, simulation
        self.width, self.height, self.fps, self.index = width, height, fps, index
        self.output = LatestFrame()
        self.lock = threading.Lock()
        self.error = None
        self.viewers = 0
        self.backend = backend or (TestPatternBackend() if simulation else Picamera2Backend())
        self.stop_event = threading.Event()

    def start(self):
        if not self.enabled:
            return
        try:
            self.backend.start(self.output, self.width, self.height, self.fps, self.index)
        except Exception as exc:
            self.error = str(exc)
            log.exception("Camera unavailable; robot controls are still available")
            try:
                self.backend.close()
            except Exception:
                log.exception("Could not close failed camera")

    def status(self):
        with self.output.cv:
            age = None if self.output.updated is None else max(0, time.monotonic() - self.output.updated)
            running = self.enabled and not self.output.finished and age is not None and age <= 3
        with self.lock:
            viewers = self.viewers
        return {"enabled": self.enabled, "running": running, "simulation": self.simulation,
                "width": self.width, "height": self.height, "fps": self.fps,
                "frameAgeSeconds": age, "viewers": viewers,
                "error": self.error or ("Waiting for camera frames" if self.enabled and not running else None)}

    def snapshot(self):
        if not self.enabled or self.error:
            raise CameraUnavailable(self.error or "Camera is disabled; start with serve --camera")
        return self.output.wait()[1]

    def open_stream(self):
        # Reserve before returning a generator so the HTTP handler can send 429.
        with self.lock:
            if self.viewers >= self.MAX_VIEWERS:
                raise CameraBusy("Camera viewer limit reached; close another stream")
            self.viewers += 1
        try:
            self.snapshot()
        except Exception:
            self._release_viewer()
            raise
        return CameraStream(self)

    def _release_viewer(self):
        with self.lock:
            self.viewers -= 1

    def _stream(self):
        sequence = 0
        try:
            while not self.stop_event.is_set():
                sequence, jpeg = self.output.wait(sequence)
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpeg)).encode("ascii") + b"\r\n\r\n" + jpeg + b"\r\n")
        except CameraUnavailable:
            return

    def close(self):
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self.output.finish()
        self.backend.close()


class CameraStream:
    """Release a viewer slot even if the HTTP response is never iterated."""
    def __init__(self, camera):
        self.camera = camera
        self.iterator = camera._stream()
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        try:
            return next(self.iterator)
        except BaseException:
            self.close()
            raise

    def close(self):
        if not self.closed:
            self.closed = True
            self.iterator.close()
            self.camera._release_viewer()
