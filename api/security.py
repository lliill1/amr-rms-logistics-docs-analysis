"""Защита cookie-сессий и локальное ограничение частоты попыток входа."""
from collections import deque
from threading import Lock
from time import monotonic

from core.auth import normalize_ip


class LoginLimiter:
    """10 попыток/минуту с IP, до 4096 активных ключей. Для одного процесса API."""
    def __init__(self):
        self._attempts = {}
        self._lock = Lock()

    def allow(self, ip: str) -> bool:
        now = monotonic()
        with self._lock:
            for key, times in list(self._attempts.items()):
                while times and times[0] <= now - 60:
                    times.popleft()
                if not times:
                    del self._attempts[key]
            if ip not in self._attempts and len(self._attempts) >= 4096:
                return False
            times = self._attempts.setdefault(ip, deque())
            if len(times) >= 10:
                return False
            times.append(now)
            return True


def allowed_transport(request) -> bool:
    if request.url.scheme == "https":
        return True
    host = request.url.hostname
    peer = normalize_ip(request.client.host if request.client else None)
    # HTTP разрешён только при локальном запуске server.py.
    return request.url.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"} and peer in {"127.0.0.1", "::1"}


def allowed_origin(request) -> bool:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return True
    # Браузерные cross-origin запросы отклоняем, включая same-site другие origins.
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site and fetch_site not in {"same-origin", "none"}:
        return False
    origin = request.headers.get("origin")
    expected = f"{request.url.scheme}://{request.url.netloc}"
    return origin is None or origin == expected
