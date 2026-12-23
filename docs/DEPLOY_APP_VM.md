# DocAnalyzer — развёртывание на VM приложения

Актуализация: 23.12.2026. Фактическая выкладка объединённого `main` на app-VM выполнена; результаты и ограничения — в [ACCEPTANCE.md](ACCEPTANCE.md). Ниже приведён воспроизводимый порядок с учётом уже существующей установки. Команды для новой установки и дополнительные меры безопасности обозначены отдельно. Не выполнять повторно миграции, создание учёток или замену работающей конфигурации без необходимости.

## 5.1. Требования и фактическая инфраструктура

| Параметр | Фактическое значение |
|---|---|
| App-VM | `docanalyzer-app`, 192.168.237.241, Ubuntu 26.04.1 LTS, x86_64 |
| DB-VM | `docanalyzer-db`, 192.168.237.240, PostgreSQL 16.16, порт 5432 |
| База | `docanalyzertest`, выделенный общий пилотный архив |
| Python приложения | 3.14.4, `/opt/docanalyzer/.venv` |
| HTTPS | `https://docanalyzer.local`, Caddy, внутренний CA |
| Backend | Uvicorn, 127.0.0.1:8000, один worker, systemd |
| Сервис Linux / PostgreSQL | `docapi` / `dmstr` |
| Пилотный проект | `DocAnalyzer pilot`, фактический ID 1 (при новой установке получить ID из seed) |

Клиент → WireGuard → HTTPS 443 → Caddy → API 127.0.0.1:8000 → PostgreSQL 192.168.237.240:5432 (TLS). Прямой доступ клиентов к 5432 не требуется. Ubuntu 24.04/Python 3.12 использовались в предыдущей локальной репетиции; это не фактические версии текущей VM. `app_api` отсутствовал на DB-VM; использована существующая роль `dmstr` с подтверждёнными DML-правами на 22 таблицы и USAGE на 19 последовательностей. Отдельная ограниченная сервисная роль может быть согласована позднее; DDL не выполняется приложением.

На чистой VM установить согласованные с инфраструктурой Python, venv, Caddy с поддержкой `request_body`, curl, postgresql-client, netcat и rsync. На фактической VM Python, venv и Caddy уже были установлены; их не переустанавливали. Проверить `python3 --version`, `caddy version` и `nc -vz -w 5 192.168.237.240 5432`.

## 5.2. SSH и каталоги

Подключить WireGuard. На Mac (для Windows использовать OpenSSH/WSL с собственным выданным ключом):

```bash
chmod 700 ~/.ssh
chmod 600 ~/.ssh/dvlp2_ed25519
ssh -i ~/.ssh/dvlp2_ed25519 dvlp2@192.168.237.241
```

DB-VM открывается в отдельном терминале клиента только авторизованным оператором:

```bash
ssh -i ~/.ssh/dbmstr2_ed25519 dbmstr2@192.168.237.240
```

Имена учёток приведены для фактического оператора; другие сотрудники используют собственные ключи. Приватные ключи не копировать между VM. Проверять отпечаток SSH при первом подключении по доверенному каналу.

На app-VM (при наличии каталогов не пересоздавать):

```bash
getent group docapi >/dev/null || sudo groupadd --system docapi
id docapi >/dev/null 2>&1 || sudo useradd --system --gid docapi --home-dir /opt/docanalyzer --shell /usr/sbin/nologin docapi
sudo install -d -o root -g docapi -m 0750 /opt/docanalyzer
sudo install -d -o docapi -g docapi -m 0750 /var/lib/docanalyzer /var/lib/docanalyzer/out
```

## 5.3. Перенос кода и обновление существующей установки

На клиенте в корне репозитория после review и интеграции:

```bash
git switch main
git pull --ff-only origin main
git status
git log -1 --oneline
git archive --format=tar.gz -o /tmp/docanalyzer-release.tar.gz HEAD
git rev-parse HEAD > /tmp/docanalyzer-release-version.txt
tar -tzf /tmp/docanalyzer-release.tar.gz | grep -E '^(\.env$|config/settings\.local\.yaml$|logs/)'
```

Последняя команда не должна вывести файлов. Не включать секреты и журналы в Git; удаление файла из дерева не очищает историю. Передать архив и хеш (Mac/WSL):

```bash
scp -i ~/.ssh/dvlp2_ed25519 /tmp/docanalyzer-release.tar.gz \
  /tmp/docanalyzer-release-version.txt dvlp2@192.168.237.241:/home/dvlp2/
```

На app-VM проверить существующие каталоги, сервис, порты и свободное место. При обновлении работающего сервиса согласовать окно обслуживания и остановить его; 23.12 сервис ещё не был установлен.

```bash
sudo ls -la /opt/docanalyzer
df -h /opt
sudo du -sh /opt/docanalyzer
BACKUP="/opt/docanalyzer-backup-$(date +%Y%m%d-%H%M%S).tar.gz"
sudo install -m 600 /dev/null "$BACKUP"
sudo tar -czf "$BACKUP" -C /opt docanalyzer
sudo tar -tzf "$BACKUP" >/dev/null && echo 'Backup OK'
RELEASE_DIR=$(mktemp -d "$HOME/docanalyzer-release.XXXXXX")
tar -xzf ~/docanalyzer-release.tar.gz -C "$RELEASE_DIR"
```

Для существующей установки применён rsync с сохранением venv, локальных настроек и данных. Сначала пробный запуск, затем реальный только после проверки списка удалений. Дополнительная мера в инструкции: явно сохранять режимы доступа и метку версии.

```bash
sudo rsync -avni --delete --chown=root:docapi \
  --exclude='/.venv/' --exclude='/config/settings.local.yaml' \
  --exclude='/.env' --exclude='/data/' --exclude='/logs/' \
  --exclude='/RELEASE_VERSION' "${RELEASE_DIR:?}/" /opt/docanalyzer/
```

Фактически 23.12 использован следующий вариант; после него потребовалось восстановить права корневого каталога:

```bash
sudo rsync -avi --delete --chown=root:docapi \
  --exclude='/.venv/' --exclude='/config/settings.local.yaml' \
  --exclude='/.env' --exclude='/data/' --exclude='/logs/' \
  --exclude='/RELEASE_VERSION' "${RELEASE_DIR:?}/" /opt/docanalyzer/
sudo chown root:docapi /opt/docanalyzer
sudo chmod 750 /opt/docanalyzer
sudo install -m 644 ~/docanalyzer-release-version.txt /opt/docanalyzer/RELEASE_VERSION
```

Проверить `namei -l /opt/docanalyzer/.venv/bin/python`, доступность кода и конфигурации от имени docapi. Не удалять данные, неизвестные локальные файлы и резервные копии. Удаление `__pycache__`, `.pyc` и временного swap-файла редактора наблюдалось при фактической синхронизации. При новой установке создать `.venv` командой `sudo python3 -m venv /opt/docanalyzer/.venv` и установить зависимости. При обновлении использовано существующее окружение:

```bash
sudo /opt/docanalyzer/.venv/bin/python -m pip install -r /opt/docanalyzer/requirements-server.txt
sudo /opt/docanalyzer/.venv/bin/python -m pip check
sudo -u docapi /opt/docanalyzer/.venv/bin/python -c "import fastapi, uvicorn, psycopg, psycopg_pool, bcrypt; print('Imports OK')"
```

Зафиксированные версии: FastAPI 0.168.4, Uvicorn 0.58.0, psycopg 3.3.10, psycopg-pool 3.3.4, bcrypt 5.1.0. Чистая установка на Ubuntu 26.04 отдельно не воспроизводилась.

## 5.4. PostgreSQL: доступ, резервная копия и RBAC

Действия на DB-VM выполняет уполномоченный администратор. Существующий архив должен быть согласован для общего пилотного доступа. Первоначально `dmstr` работал через SSH-туннель, но прямое соединение с app-VM отклонялось `pg_hba.conf`. На DB-VM:

```bash
sudo -u postgres psql -P pager=off -c 'SHOW hba_file;'
sudo -u postgres psql -P pager=off -c 'SHOW ssl;'
sudo cp -a /etc/postgresql/16/main/pg_hba.conf /etc/postgresql/16/main/pg_hba.conf.backup-$(date +%Y%m%d-%H%M%S)
sudo nano /etc/postgresql/16/main/pg_hba.conf
```

Фактически добавлено узкое правило (не дублировать при повторной установке):

```conf
hostssl docanalyzertest dmstr 192.168.237.241/32 scram-sha-256
```

Проверить отсутствие ошибок и включённый SSL, затем перечитать конфигурацию:

```bash
sudo -u postgres psql -P pager=off -c 'SELECT line_number,error FROM pg_hba_file_rules WHERE error IS NOT NULL;'
sudo -u postgres psql -P pager=off -c 'SELECT pg_reload_conf();'
```

На app-VM проверить (пароль вводится интерактивно):

```bash
psql 'host=192.168.237.240 port=5432 dbname=docanalyzertest user=dmstr sslmode=require' -W
```

`sslmode=require` требует шифрования, но сам по себе не гарантирует проверку имени и идентичности DB-сервера; переход на `verify-full` требует согласованного CA и имени. Не ослаблять правила до `trust` или широких подсетей. Существующая учётка имела требуемые права, новые GRANT не потребовались.

На DB-VM перед подготовкой схемы сделать резервную копию (фактический архив: `/var/backups/docanalyzertest_before_pilot_20261223-151620.dump`):

```bash
BACKUP="/var/backups/docanalyzertest_before_pilot_$(date +%Y%m%d-%H%M%S).dump"
sudo install -o postgres -g postgres -m 600 /dev/null "$BACKUP"
sudo -u postgres pg_dump -Fc -d docanalyzertest -f "$BACKUP"
sudo -u postgres pg_restore -l "$BACKUP" >/dev/null && echo 'Database backup OK'
```

Передать из актуального main с Mac/WSL:

```bash
scp -i ~/.ssh/dbmstr2_ed25519 scripts/prepare_postgres_for_app.sql \
  scripts/seed_pilot_rbac.sql dbmstr2@192.168.237.240:/home/dbmstr2/
```

На DB-VM проверить на отдельной копии, особенно при расхождении версий схемы:

```bash
TEST_DB="docanalyzer_pilot_check_$(date +%Y%m%d%H%M%S)"
sudo -u postgres createdb "$TEST_DB"
sudo -u postgres pg_restore --exit-on-error -d "$TEST_DB" "$BACKUP"
sudo -u postgres psql -d "${TEST_DB:?}" -v ON_ERROR_STOP=1 -P pager=off < ~/prepare_postgres_for_app.sql
sudo -u postgres psql -d "${TEST_DB:?}" -v ON_ERROR_STOP=1 -P pager=off < ~/seed_pilot_rbac.sql
sudo -u postgres psql -d "${TEST_DB:?}" -v ON_ERROR_STOP=1 -P pager=off < ~/seed_pilot_rbac.sql
```

Проверить сохранность данных, одинаковый ID при повторном seed и отсутствие ошибок. На фактической копии дважды успешно прошёл prepare и один запуск seed подтверждён журналом; повтор seed следует фиксировать отдельно. Только после проверки и согласования выполнять на основной выделенной БД:

```bash
sudo -u postgres psql -d docanalyzertest -v ON_ERROR_STOP=1 -P pager=off < ~/prepare_postgres_for_app.sql
sudo -u postgres psql -d docanalyzertest -v ON_ERROR_STOP=1 -P pager=off < ~/seed_pilot_rbac.sql
sudo -u postgres psql -d docanalyzertest -P pager=off -c "SELECT id,name FROM projects WHERE archived_at IS NULL; SELECT r.code,p.code FROM role_permissions rp JOIN roles r ON r.id=rp.role_id JOIN permissions p ON p.id=rp.permission_id WHERE r.code IN ('pilot_admin','pilot_analyst');"
```

Сохранить фактический ID. Не запускать одновременно альтернативные prepare-скрипты. Не удалять временную БД и резервные копии без согласованного срока хранения. Пилотные роли имеют одинаковый полный доступ к общему архиву; изоляции по проектам нет.

## 5.5. Конфигурация и секрет на app-VM

Если локального YAML ещё нет, создать из шаблона:

```bash
cd /opt/docanalyzer
sudo install -o root -g docapi -m 0640 deploy/settings.server.yaml config/settings.local.yaml
```

Если есть — сначала сохранить копию и сверить с шаблоном, затем `sudo nano /opt/docanalyzer/config/settings.local.yaml`. Фактические настройки:

```yaml
auth:
  mode: required
  session_ttl_seconds: 86400
  legacy_operator_login: ""
  pilot_project_id: 1
  expose_docs: false
server:
  heavy_jobs: false
llm:
  enabled: false
search:
  use_vectors: false
ocr:
  enabled: false
paths:
  data_dir: /var/lib/docanalyzer
  output_dir: /var/lib/docanalyzer/out
  db_file: /var/lib/docanalyzer/docanalyzer.sqlite
database:
  url: ""
```

ID 1 относится только к текущей БД. URL передаётся через защищённый env; SQLite путь не является подтверждением использования SQLite. Создание env с интерактивным вводом, URL-кодированием и отказом от перезаписи существующего файла:

```bash
sudo python3 - <<'PY'
import os
from getpass import getpass
from urllib.parse import quote
password = getpass('PostgreSQL password (dmstr): ')
if not password:
    raise SystemExit('Empty password')
url = 'postgresql://dmstr:' + quote(password, safe='') + '@192.168.237.240:5432/docanalyzertest?sslmode=require'
fd = os.open('/etc/docanalyzer.env', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as f:
    f.write('DOCANALYZER_DATABASE_URL=' + url + '\n')
print('Environment file created')
PY
sudo ls -l /etc/docanalyzer.env
```

Ожидается root:root, 0600. Не выводить содержимое, не передавать пароль в командной строке/Git/чате. Если секрет ранее попадал в историю Git, согласовать замену; статус замены не подтверждён.

## 5.6. systemd и Caddy

На app-VM:

```bash
sudo install -m 644 /opt/docanalyzer/deploy/docanalyzer-api.service /etc/systemd/system/docanalyzer-api.service
sudo systemctl daemon-reload
sudo systemctl enable --now docanalyzer-api
sudo systemctl status docanalyzer-api --no-pager
curl -i http://127.0.0.1:8000/api/health
curl -i http://127.0.0.1:8000/api/documents
```

Ожидаются active, 200 и 401. Unit запускает `api.app:create_app --factory` на loopback, доверяет forwarded headers только от loopback, использует одного worker и env-файл. При ошибке посмотреть `sudo journalctl -u docanalyzer-api -n 50 --no-pager`, скрыв секреты перед публикацией.

Caddy уже был установлен. Его исходная конфигурация содержала только статическую страницу `docanalyzer.local`. При наличии других сайтов не заменять весь файл. Фактическая последовательность:

```bash
sudo cp -a /etc/caddy/Caddyfile /etc/caddy/Caddyfile.backup-$(date +%Y%m%d-%H%M%S)
sudo sed 's/docanalyzer.example.internal/docanalyzer.local/g' /opt/docanalyzer/deploy/Caddyfile | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
sudo systemctl status caddy --no-pager
```

Reload выполнять только после `Valid configuration`. Шаблон использует `tls internal`, gzip, лимит 10MB, защитные заголовки, закрывает docs/redoc/openapi и проксирует на 127.0.0.1:8000. При неуспехе восстановить сохранённый Caddyfile, проверить и перечитать конфигурацию. Не отключать HTTPS/CSRF. Для корпоративного PKI согласовать сертификат, ключ и доверие отдельно.

Проверка с самой VM без отключения TLS-проверки:

```bash
CA=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
sudo curl --cacert "$CA" --resolve docanalyzer.local:443:127.0.0.1 -i https://docanalyzer.local/api/health
sudo curl --cacert "$CA" --resolve docanalyzer.local:443:127.0.0.1 -i https://docanalyzer.local/api/documents
```

## 5.7. Клиентский DNS и доверенный HTTPS

На Mac при включённом WireGuard проверить `dscacheutil -q host -a name docanalyzer.local` и `nc -vz -w 5 192.168.237.241 443`. В фактическом прогоне имя не разрешалось. Локальный обход (не исправляет корпоративный DNS): сохранить `/etc/hosts`, добавить `192.168.237.241 docanalyzer.local`, затем очистить кеш.

```bash
sudo cp -p /etc/hosts /etc/hosts.backup
sudo nano /etc/hosts
sudo dscacheutil -flushcache
sudo killall -HUP mDNSResponder
```

На app-VM получить только публичный корневой сертификат (не приватный ключ):

```bash
sudo install -o dvlp2 -m 644 /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt /home/dvlp2/caddy-root.crt
```

На Mac:

```bash
scp -i ~/.ssh/dvlp2_ed25519 dvlp2@192.168.237.241:/home/dvlp2/caddy-root.crt ~/Downloads/caddy-root.crt
openssl x509 -in ~/Downloads/caddy-root.crt -noout -subject -fingerprint -sha256
```

Сверить отпечаток по доверенному каналу с администратором перед установкой CA. После подтверждения:

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ~/Downloads/caddy-root.crt
```

Для Ubuntu: `sudo cp root.crt /usr/local/share/ca-certificates/caddy-root.crt` и `sudo update-ca-certificates`. Для Windows — импорт проверенного root.crt в доверенные корневые центры сертификации через корпоративную политику/администратора; при необходимости согласованный hosts-файл Windows. Windows в серверной приёмке не проверялась. Не использовать `curl -k` как критерий успеха. Открыть https://docanalyzer.local и проверить отсутствие предупреждений браузера.

## 5.8. Пилотные пользователи

На app-VM, после seed и установки env:

```bash
sudo systemd-run --pty --wait --collect --property=User=docapi --property=Group=docapi --property=WorkingDirectory=/opt/docanalyzer --property=EnvironmentFile=/etc/docanalyzer.env /bin/bash
```

Внутри оболочки:

```bash
cd /opt/docanalyzer
source .venv/bin/activate
read -rp 'Pilot project ID: ' PILOT_ID
python scripts/pilot_users.py create --login pilot_admin --full-name 'Pilot Admin' --project-id "$PILOT_ID" --role pilot_admin
python scripts/create_user.py --login pilot_analyst --full-name 'Pilot Analyst' --project-id "$PILOT_ID" --role pilot_analyst
python scripts/create_user.py --login pilot_no_member --full-name 'No membership'
exit
```

Пароли вводить интерактивно, минимум 12 символов. При `UniqueViolation` проверить наличие логина и членство SQL-запросом, не удалять существующую учётку и не сбрасывать последовательность без диагностики. В фактическом прогоне pilot_admin уже присутствовал с корректным членством; последовательность была исправна. Для существующего пользователя применять штатные `grant`/`password` при необходимости, см. [PILOT_USERS.md](PILOT_USERS.md). Отмечено предупреждение `PythonFinalizationError` при завершении CLI на Python 3.14; работа сервиса и вход пользователей подтверждены, причина не устранена.

## 5.9. Приёмка и обслуживание

На клиенте из корня репозитория:

```bash
bash deploy/smoke-check.sh https://docanalyzer.local
```

Скрипт проверяет health 200, документы без cookie 401, `/api/docs` и `/api/openapi.json` 404, UI 200. В отдельных сессиях проверить вход pilot_admin и pilot_analyst (рабочие API доступны), pilot_no_member (вход возможен, рабочий раздел 403), logout, RMS/general, поиск, cookie Secure/HttpOnly/SameSite. Отдельный расширенный прогон с `scripts/check_pilot_local.py --project-id ID --require-hits` описан в PILOT_USERS.md; не считать выполненным без вывода. Проверить перезапуск:

```bash
# app-VM
sudo systemctl restart docanalyzer-api
sudo systemctl is-active docanalyzer-api
sudo systemctl is-enabled docanalyzer-api
# клиент — после восстановления health
bash deploy/smoke-check.sh https://docanalyzer.local
```

Сетевой контроль с WireGuard:

```bash
# клиент: 443 доступен, 5432 недоступен
nc -vz -w 5 192.168.237.241 443
nc -vz -w 5 192.168.237.240 5432
# app-VM: 5432 доступен
nc -vz -w 5 192.168.237.240 5432
```

Совместную проверку с администратором зафиксировать отдельно. Не считать общий DNS исправленным на основании hosts одного клиента. При обновлении согласовать окно обслуживания, резервную копию БД, совместимость схемы и откат. Сохранять `/etc/docanalyzer.env`, `/var/lib/docanalyzer`, предыдущий релиз и локальный YAML; для отката остановить сервис и восстановить проверенную версию, unit/Caddyfile при необходимости. Откат схемы требует отдельного согласования. После окончания пилота отключить временные учётки по согласованию. Не публиковать пароль, cookie и приватные ключи.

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
