"""Start the existing tournament AI worker alongside the normal bot.

The worker is a separate process, not an asyncio task. No AI HTTP calls or
editorial scans execute on the gameplay event loop. An explicit persistent
queue is required; never fall back to a fresh temporary budget ledger.
"""
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

logger = logging.getLogger(__name__)
RESTART_DELAY = 30
MAX_RESTARTS = 3


def ready():
    from engine import context_commentary as C
    from services import commentary_ai as Q
    if os.getenv("CMU_COMMENTARY_AUTOSTART", "1").strip().lower() in ("0", "false", "no", "off"):
        logger.info("Tournament AI worker: automatic startup disabled")
        return False
    if not C.enabled() or not Q.configured():
        logger.info("Tournament AI worker: disabled by existing commentary flags")
        return False
    missing = [name for name in ("CMU_COMMENTARY_QUEUE_PATH", "OPENAI_API_KEY", "CMU_COMMENTARY_MODEL")
               if not os.getenv(name, "").strip()]
    if missing:
        logger.warning("Tournament AI worker not started; missing configuration: %s", ", ".join(missing))
        return False
    return True


class Supervisor:
    def __init__(self):
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, name="tournament-ai-supervisor", daemon=True)
        self.process = None
        self.lock = threading.Lock()

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        for attempt in range(MAX_RESTARTS + 1):
            if self.stopping.is_set():
                return
            try:
                env = os.environ.copy()
                env["CMU_COMMENTARY_PARENT_PID"] = str(os.getpid())
                env["PYTHONUNBUFFERED"] = "1"
                with self.lock:
                    if self.stopping.is_set():
                        return
                    self.process = subprocess.Popen(
                        [sys.executable, "-m", "services.commentary_ai"],
                        cwd=str(Path(__file__).resolve().parents[1]), env=env)
                    proc = self.process
                logger.info("Tournament AI worker process started (pid=%s)", proc.pid)
                while not self.stopping.wait(1):
                    code = proc.poll()
                    if code is not None:
                        break
                else:
                    return
                with self.lock:
                    if self.process is proc:
                        self.process = None
                if code == 0:
                    # An existing worker owns this persistent queue, or the
                    # worker exited normally. Never create a competing process.
                    logger.info("Tournament AI worker exited normally (another worker may own the queue)")
                    return
                logger.warning("Tournament AI worker exited (code=%s)", code)
            except Exception:
                logger.warning("Tournament AI worker launch failed", exc_info=True)
            if attempt < MAX_RESTARTS and self.stopping.wait(RESTART_DELAY):
                return
        logger.error("Tournament AI worker stopped after bounded restart attempts; gameplay remains available")

    def stop(self):
        self.stopping.set()
        with self.lock:
            proc = self.process
            self.process = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                logger.warning("Tournament AI worker shutdown incomplete")
        if self.thread.is_alive():
            self.thread.join(timeout=2)


def start():
    """Best-effort, called once by the ordinary bot entry point."""
    try:
        if not ready():
            return None
        from services.tournament_commentary import completion_url
        completion_url()
        path = Path(os.environ["CMU_COMMENTARY_QUEUE_PATH"]).expanduser().resolve()
        # Canonicalize in the parent too so producer and child use exactly
        # the same file, regardless of the child's working directory.
        path.parent.mkdir(parents=True, exist_ok=True)
        os.environ["CMU_COMMENTARY_QUEUE_PATH"] = str(path)
        return Supervisor().start()
    except Exception:
        logger.warning("Tournament AI worker startup unavailable; gameplay continues", exc_info=True)
        return None
