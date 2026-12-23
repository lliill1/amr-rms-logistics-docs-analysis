import getpass
import json
import statistics
import time
import urllib.request
import http.cookiejar

BASE = "http://127.0.0.1:8501"

cookies = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(cookies)
)

login = input("Логин DocAnalyzer: ")
password = getpass.getpass("Пароль DocAnalyzer: ")

def request(path, method="GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers=headers,
        method=method
    )
    with opener.open(req, timeout=60) as response:
        return response.read()

req = urllib.request.Request(
    BASE + "/api/auth/login",
    data=json.dumps({
        "login": login,
        "password": password
    }).encode(),
    headers={"Content-Type": "application/json"}
)

with opener.open(req, timeout=30) as response:
    print("Авторизация:", response.status)

tests = [
    ("Каталог", lambda: request("/api/documents")),
    ("Список фактов", lambda: request("/api/requirements")),
    ("Поиск", lambda: request(
        "/api/ask",
        method="POST",
        body={
            "question": "Какие основные процессы внутрипроизводственной логистики описаны в документе?",
            "only_current": True,
            "profile": "rms"
        }
    )),
]

for name, operation in tests:
    operation()
    timings = []
    for _ in range(5):
        start = time.perf_counter()
        operation()
        timings.append((time.perf_counter() - start) * 1000)
    print(f"{name}: медиана {statistics.median(timings):.1f} мс")