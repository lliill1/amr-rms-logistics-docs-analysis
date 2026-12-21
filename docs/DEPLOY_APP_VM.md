# DocAnalyzer — развёртывание на VM приложения

Статус: пакет выкладки из main дополнен инструкцией пилотного RBAC и локального прогона поверх канонической схемы PostgreSQL. Фактические результаты и оставшиеся проверки — в ACCEPTANCE.md. До производственной выкладки обязателен прогон на чистой Ubuntu 24.04 и тестовой PostgreSQL. Не применять к рабочей БД для экспериментов.

## 5.1. Требования

Ubuntu 24.04, sudo, Python 3.12, Caddy с поддержкой request_body, внутреннее DNS-имя, доверенный TLS CA. Клиент → WireGuard → HTTPS 443 → Caddy → API 127.0.0.1:8000 → PostgreSQL 192.168.237.240:5432. Роль app_api, готовая схема, права DML и последовательностей выдаются ведущим по БД; DDL не выполняется приложением. Для локальной приёмки использовать отдельную тестовую PostgreSQL с необходимыми расширениями (включая pgvector). Фактический прогон выполнен на PostgreSQL 18.7; вариант compose ниже использует версию из docker-compose.yml и отдельно не проверялся.

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv caddy curl postgresql-client netcat-openbsd
python3.12 --version
caddy version
nc -vz -w 5 192.168.237.240 5432
```

Согласовать с инфраструктурой разрешённые сети, DNS и CA; публичный домен не нужен. Если установленная версия Caddy не поддерживает request_body, согласовать обновление до поддерживаемой версии, не игнорировать ошибку validate.

## 5.2. Пользователи и каталоги

```bash
getent group docapi >/dev/null || sudo groupadd --system docapi
id docapi >/dev/null 2>&1 || sudo useradd --system --gid docapi --home-dir /opt/docanalyzer --shell /usr/sbin/nologin docapi
sudo install -d -o root -g docapi -m 0750 /opt/docanalyzer
sudo install -d -o docapi -g docapi -m 0750 /var/lib/docanalyzer /var/lib/docanalyzer/out
```

Код принадлежит root, доступен для чтения docapi; данные доступны для записи docapi. Деплой выполняется оператором с sudo.

## 5.3. Код и venv

На ПК разработчика после интеграции файлов пакета, review и тестов:

```bash
git status --short
git archive --format=tar.gz -o docanalyzer-release.tar.gz HEAD
```

Передать архив на VM по согласованному защищённому каналу. На VM из каталога с архивом:

```bash
sudo tar -xzf docanalyzer-release.tar.gz -C /opt/docanalyzer
cd /opt/docanalyzer
sudo chown -R root:docapi /opt/docanalyzer
sudo chmod -R g+rX,o-rwx /opt/docanalyzer
sudo python3.12 -m venv .venv
sudo .venv/bin/python -m pip install -r requirements-server.txt
sudo .venv/bin/python -m pip check
sudo -u docapi .venv/bin/python -c 'from api.app import create_app'
```

Список requirements-server.txt включает все runtime-зависимости из предоставленного requirements.txt, включая парсеры, OCR-библиотеки и отчёты; исключены Streamlit и тестовые зависимости. В отдельном чистом venv проверить pip install, pip check, импорт, затем сборку create_app() с тестовой БД.

## 5.4. Конфиг и секрет

```bash
sudo install -o root -g docapi -m 0640 deploy/settings.server.yaml config/settings.local.yaml
sudo touch /etc/docanalyzer.env
sudo chown root:root /etc/docanalyzer.env
sudo chmod 0600 /etc/docanalyzer.env
sudoedit /etc/docanalyzer.env
```

Единственная обязательная строка файла (заменить все плейсхолдеры):

```ini
DOCANALYZER_DATABASE_URL=postgresql://app_api:PASSWORD@192.168.237.240:5432/DBNAME
```

Спецсимволы пароля кодировать для URL; секрет не передавать в аргументах процессов, Git или чатах. Проверить права на файл. Ключи auth.expose_docs, server.heavy_jobs и llm.enabled реализованы в коде. Для пилота отключены загрузка и обработка архивов, эмбеддинги, извлечение и генерация отчётов; выключены Ollama, OCR и векторный поиск. Legacy operator отключён. Cookie должна быть Secure, HttpOnly, SameSite; forwarded headers принимаются только от Caddy. Для выделенного пилотного архива ведущий по БД запускает `scripts/seed_pilot_rbac.sql` после канонического prepare, затем задаёт фактический `auth.pilot_project_id` в локальных настройках. При пустом legacy-логине доступ получают только участники этого активного проекта с разрешением `pilot.workspace.full`. Без ID доступ закрыт. Это предусмотренный инструкцией промежуточный вариант для одного общего архива; проектной изоляции документов пока нет. Не использовать для нескольких независимых архивов и не включать legacy-оператора для каждого пользователя. См. PILOT_USERS.md.

## 5.5. systemd и Caddy

```bash
sudo install -m 0644 deploy/docanalyzer-api.service /etc/systemd/system/docanalyzer-api.service
sudo systemctl daemon-reload
sudo systemctl enable --now docanalyzer-api
sudo install -m 0644 deploy/Caddyfile /etc/caddy/Caddyfile
sudoedit /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
```

Заменить docanalyzer.example.internal на реальное имя. Если Caddy обслуживает другие сервисы, добавить сайт в существующую конфигурацию вместо её замены. Вариант 1: корпоративный PKI — заменить `tls internal` на `tls /etc/caddy/certs/docanalyzer.crt /etc/caddy/certs/docanalyzer.key`, файлы и права чтения для caddy согласовать с инфраструктурой. Вариант 2: `tls internal` — Caddy выпускает сертификат локальным CA; инфраструктура устанавливает его корневой сертификат доверенным на клиентские устройства. Для корпоративного ACME согласовать отдельную конфигурацию и доступность CA. Не использовать curl -k как критерий успеха. HSTS включать после подтверждения доверия и политики инфраструктуры. Лимит тела 10MB выбран для пилота, согласовать с реальными маршрутами. Один worker обязателен из-за jobs в памяти.

## 5.6. Проверки после установки

```bash
sudo systemctl status docanalyzer-api --no-pager
sudo journalctl -u docanalyzer-api -n 50 --no-pager
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/health
bash deploy/smoke-check.sh https://docanalyzer.example.internal
sudo systemctl restart docanalyzer-api
for i in $(seq 1 10); do
  code=$(curl -s --max-time 1 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/health || true)
  if [ "$code" = 200 ]; then echo 'health OK'; break; fi
  sleep 1
done
[ "$code" = 200 ]
```

Подставить реальное DNS. Health 200, документы без cookie 401, docs/openapi/redoc недоступны, UI 200. Из браузера по HTTPS: экран входа; войти двумя пилотными учётками с разрешением и одной без членства в отдельных сессиях; проверить доступные проекты и список permissions в /api/auth/me, личный кабинет, историю, logout и блокировку. При настроенном пилотном проекте первые две учётки должны получить 200 на /api/meta, /api/status, /api/documents и POST /api/ask; учётка без членства — 403. Проверить RMS/general по PILOT_USERS.md. Проверить Secure/HttpOnly/SameSite в DevTools, отсутствие traceback в журнале. Проверить время восстановления health (~10 секунд). После merge пула переустановить чистый venv и повторить health и вход; не добавлять второй путь подключения к БД. Не публиковать cookie и пароли в отчёте.

## 5.7. Обновление версии

Согласовать окно обслуживания и резервное копирование БД с ведущим. Подготовить новый git archive, проверить на тестовой VM. Остановить сервис, сохранить предыдущий релиз и локальный конфиг отдельно с ограниченными правами, извлечь новый релиз в чистый каталог, создать новый venv. Не накладывать архив поверх старого кода (останутся удалённые файлы). Пример для VM с одним приложением, из каталога с новым архивом:

```bash
sudo systemctl stop docanalyzer-api
cd /opt
sudo mv docanalyzer "docanalyzer.previous.$(date +%Y%m%d%H%M%S)"
sudo install -d -o root -g docapi -m 0750 /opt/docanalyzer
```

Повторить 5.3 с абсолютным путём к новому архиву; восстановить проверенный локальный конфиг из предыдущего релиза, согласовав изменения с новым шаблоном. /etc/docanalyzer.env и /var/lib/docanalyzer сохраняются. Миграции выполняет ведущий БД отдельной ролью, не app_api. Повторить 5.5–5.6. При неуспехе остановить службу и вернуть предыдущий каталог, unit/Caddyfile при их изменении; совместимость схемы при откате согласовать с ведущим по БД.

## 5.8. Пилотные пользователи

Порядок seed, настройки `auth.pilot_project_id`, создания двух пользователей, смены пароля, блокировки и диагностики 403 описан в [PILOT_USERS.md](PILOT_USERS.md). На VM подготовку схемы и seed выполняет ведущий по БД под согласованной ролью, не под app_api. Для CLI на VM используйте временную интерактивную оболочку с существующим защищённым env (оператор с sudo):

```bash
sudo systemd-run --pty --wait --collect --property=User=docapi --property=Group=docapi --property=WorkingDirectory=/opt/docanalyzer --property=EnvironmentFile=/etc/docanalyzer.env /bin/bash
```

Внутри неё выполняйте команды из PILOT_USERS.md через `.venv/bin/python`. Если app_api не имеет прав управления учётками, используйте согласованную административную роль через отдельный временный env. Не выдавайте app_api DDL-права. После приёмки отключите временные учётки; пароли и cookie не включайте в отчёт.

## Приёмка и merge

Ветка пилотного доступа создаётся от ветки канонической схемы PostgreSQL, пока её PR не влит в main; после merge схемы обновить базу PR на main и проверить diff. Запустить `python -m pytest -q` в dev-окружении (pytest.ini ограничивает сбор тестов каталогом tests; server_auth_test.py — ручной PostgreSQL harness), выполнить локальный прогон ниже и review второго разработчика. Заполнить ACCEPTANCE.md по факту. Не утверждать, что тесты пройдены, если они не запускались.

## Локальная репетиция без ESXi/WireGuard (WSL Ubuntu 24.04)

На отдельной тестовой БД, из корня репозитория. При существующем PostgreSQL пропустите Docker; используйте канонический prepare из SCHEMA_POSTGRES.md. Не удаляйте существующие volumes.

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv postgresql-client curl
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-server.txt
python -m pip check
# Только если выбран Docker: отдельный compose-проект, порт 55432 из docker-compose.yml.
read -rsp 'Local PostgreSQL password: ' POSTGRES_PASSWORD; printf '\n'
export POSTGRES_PASSWORD
docker compose -p docanalyzer-pilot up -d db
docker compose -p docanalyzer-pilot exec db pg_isready -U doc -d docanalyzer
# Дождитесь accepting connections; при установленном PostgreSQL пропустите блок Docker.
read -rsp 'Local PostgreSQL URL: ' DOCANALYZER_DATABASE_URL; printf '\n'
export DOCANALYZER_DATABASE_URL
psql "$DOCANALYZER_DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/prepare_postgres_for_app.sql
psql "$DOCANALYZER_DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/seed_pilot_rbac.sql
```
Для Docker используйте URL вида `postgresql://doc:<password>@127.0.0.1:55432/docanalyzer` (пароль при необходимости URL-кодировать). Если порт занят, не удаляйте чужие контейнеры или volumes; используйте отдельную БД либо согласованный локальный порт. Если settings.local.yaml уже существует, сохраните его и вручную объедините настройки, не перезаписывая секреты. Иначе `cp deploy/settings.server.yaml config/settings.local.yaml`. Замените paths на `data/pilot`, `data/pilot/out`, `data/pilot/docanalyzer.sqlite` соответственно. Установите `auth.pilot_project_id` по результату seed, оставьте `legacy_operator_login: ""`. Создайте учётки по PILOT_USERS.md.

```bash
python -c "from api.app import create_app; from core.db import close_all_pools; create_app(); close_all_pools(); print('app ok')"
python -m uvicorn api.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```
В другом терминале:
```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/health
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/documents
```
Ожидаются 200 и 401. `deploy/smoke-check.sh` рассчитан на HTTPS; для локального HTTP используйте команды выше и дополнительно проверьте `/` (200), `/api/docs` и `/api/openapi.json` (404). В браузере откройте http://127.0.0.1:8000. Для обработки демо временно включите `server.heavy_jobs: true` только на тестовом стенде, перезапустите сервис и выполните `python scripts/make_demo_archive.py`; обработайте `data/demo_archive` через UI, затем верните серверную политику. Проверки RMS/general и учёток — PILOT_USERS.md. Фактический результат отмечайте в ACCEPTANCE.md; данный локальный сценарий не заменяет проверку Caddy/systemd на VM.

После обработки демо выполните `python scripts/check_pilot_local.py --project-id <ID> --require-hits` (подставьте фактический числовой ID). Скрипт проверяет живой локальный HTTP-сервис и учётки; пароли вводятся интерактивно. После прогона отключите временные учётки при необходимости. Остановка стенда: Ctrl+C в терминале Uvicorn; для отдельного Docker-проекта — `docker compose -p docanalyzer-pilot stop` (volume сохраняется).


## Локальная репетиция: macOS + Docker Desktop (Ubuntu 24.04)

Проверено 18.12.2026: macOS ARM64, контейнер linux/amd64, Python 3.12, PostgreSQL 18.7 на хосте. Windows-разработчики могут использовать предыдущий сценарий WSL2; он не проверялся в этом прогоне. Docker-вариант не заменяет production HTTPS/systemd.

1. На хосте подготовьте отдельную тестовую PostgreSQL, выполните prepare и seed по PILOT_USERS.md, создайте учётки и обработайте демо-архив по предыдущему разделу. В фактическом прогоне получено 5 документов и 16 чанков. Остановите нативный Uvicorn и верните `server.heavy_jobs: false`; оставьте `llm.enabled: false`, `search.use_vectors: false`, `ocr.enabled: false`, `auth.mode: required`, пустой legacy-логин, фактический ID проекта и `auth.expose_docs: false`.
2. Из корня репозитория на Mac запустите контейнер (порт доступен только на loopback хоста):

```bash
docker run --rm -it --platform linux/amd64 \
  --name docanalyzer-rehearsal \
  -p 127.0.0.1:8000:8000 \
  -v "$PWD:/app" -w /app ubuntu:24.04 bash
```

3. В контейнере:

```bash
apt-get update
apt-get install -y python3 python3-venv curl postgresql-client
python3 -m venv /opt/docanalyzer-venv
source /opt/docanalyzer-venv/bin/activate
python -m pip install -r requirements-server.txt --timeout 60 --retries 10
python -m pip check
getent ahostsv4 host.docker.internal
read -rsp 'Test PostgreSQL URL: ' DOCANALYZER_DATABASE_URL; printf '\n'
export DOCANALYZER_DATABASE_URL
psql "$DOCANALYZER_DATABASE_URL" -c 'SELECT current_database();'
python -m uvicorn api.app:create_app --factory --host 0.0.0.0 --port 8000 --workers 1
```

URL должен указывать на тестовую БД хоста, например `postgresql://USER@host.docker.internal:5432/DBNAME` (при необходимости добавить URL-кодированный пароль). Не публикуйте реальный URL. Если DNS PyPI временно недоступен, проверьте `getent hosts pypi.org` и `curl -I --connect-timeout 10 https://pypi.org`, затем повторите pip. Если `host.docker.internal` не разрешается, проверьте настройки Docker Engine: в фактическом прогоне помогло удаление принудительных публичных DNS. Это глобальное изменение, согласуйте его и сохраните исходный JSON. Перезапуск удаляет контейнер с `--rm`; при необходимости сохраните только чистое окружение без секретов или создайте его заново. Не открывайте PostgreSQL на всех интерфейсах ради теста: в фактическом прогоне подключение работало при `listen_addresses=localhost`.

4. Во втором терминале Mac запустите проверку внутри того же контейнера:

```bash
docker exec -it docanalyzer-rehearsal bash
source /opt/docanalyzer-venv/bin/activate
curl -i http://127.0.0.1:8000/api/documents
read -rp 'Pilot project ID: ' PILOT_ID
python scripts/check_pilot_local.py --project-id "$PILOT_ID" --require-hits
```

Ожидаются 401 и `HTTP smoke check passed`. Пароли вводятся интерактивно. Через опубликованный порт браузер хоста открывает UI, но API возвращает 403 «Требуется HTTPS (кроме localhost)»: запрос приходит из виртуальной сети Docker. Не отключайте защиту и не меняйте ожидаемый 401. Браузерную проверку выполните при нативном локальном запуске на хосте; полноценный HTTPS-путь проверяется отдельно на VM. `deploy/smoke-check.sh` оставлен для HTTPS, локальный прогон выполняет `scripts/check_pilot_local.py`.

5. Остановите Uvicorn через Ctrl+C и выйдите из контейнера (`exit`); при необходимости с хоста `docker stop docanalyzer-rehearsal`. Контейнер с --rm удаляется, тестовая БД хоста сохраняется. Не удаляйте чужие volumes. Не публикуйте локальные образы, содержащие секреты.
