# DocAnalyzer — развёртывание на VM приложения

Статус: инструкция интегрирована в предоставленный main (e74ef03). До производственной выкладки обязателен прогон на чистой Ubuntu 24.04 и тестовой PostgreSQL; см. ACCEPTANCE.md. Не применять к рабочей БД для экспериментов.

## 5.1. Требования

Ubuntu 24.04, sudo, Python 3.12, Caddy с поддержкой request_body, внутреннее DNS-имя, доверенный TLS CA. Клиент → WireGuard → HTTPS 443 → Caddy → API 127.0.0.1:8000 → PostgreSQL 192.168.237.240:5432. Роль app_api, готовая схема, права DML и последовательностей выдаются ведущим по БД; DDL не выполняется приложением. Для локальной приёмки использовать отдельный PostgreSQL 16 с необходимыми расширениями (включая pgvector, если требуется схемой).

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

Спецсимволы пароля кодировать для URL; секрет не передавать в аргументах процессов, Git или чатах. Проверить права на файл. Ключи auth.expose_docs, server.heavy_jobs и llm.enabled реализованы в коде. Для пилота отключены загрузка и обработка архивов, эмбеддинги, извлечение и генерация отчётов; выключены Ollama, OCR и векторный поиск. Legacy operator отключён. Cookie должна быть Secure, HttpOnly, SameSite; forwarded headers принимаются только от Caddy. Важно: в предоставленном main рабочие разделы используют get_legacy_user, а не проектные права. Поэтому все пилотные роли могут входить и пользоваться личным кабинетом и историей, но рабочие разделы получают 403. Не включать legacy_operator_login на многопользовательском сервере. Полноценный доступ к рабочим данным требует отдельной реализации проектной изоляции и RBAC; это блокер полной функциональной приёмки, а не ошибка пакета установки.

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

Подставить реальное DNS. Health 200, документы без cookie 401, docs/openapi/redoc недоступны, UI 200. Из браузера по HTTPS: экран входа; войти тремя пилотными учётками в отдельных сессиях; проверить доступные проекты и список permissions в /api/auth/me, личный кабинет, историю, logout и блокировку. На текущем main рабочие разделы должны быть закрыты с 403 для всех трёх ролей; полноценную проверку различающихся проектных действий выполнить после реализации RBAC рабочих маршрутов. Проверить Secure/HttpOnly/SameSite в DevTools, отсутствие traceback в журнале. Проверить время восстановления health (~10 секунд). После merge пула переустановить чистый venv и повторить health и вход; не добавлять второй путь подключения к БД. Не публиковать cookie и пароли в отчёте.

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

Скрипт scripts/pilot_users.py — отдельная обёртка, не перезаписывает существующий create_user.py. Использует существующие core.auth.connect_existing, hash_password, core.db.one; схема сверена с core/auth.py, core/permissions.py и scripts/create_user.py предоставленного main. На тестовой БД запросить реальные ID и коды:

```sql
SELECT id, name FROM projects WHERE archived_at IS NULL;
SELECT id, code FROM roles;
SELECT r.code, p.code FROM roles r JOIN role_permissions rp ON rp.role_id=r.id JOIN permissions p ON p.id=rp.permission_id ORDER BY r.code,p.code;
```

На VM удобно открыть временную интерактивную оболочку docapi с env через systemd, без вывода секретов (оператор с sudo):

```bash
sudo systemd-run --pty --wait --collect --property=User=docapi --property=Group=docapi --property=WorkingDirectory=/opt/docanalyzer --property=EnvironmentFile=/etc/docanalyzer.env /bin/bash
```

Внутри неё (10 и role codes — примеры, заменить фактическими):

```bash
.venv/bin/python scripts/pilot_users.py create --login pilot_admin --full-name 'Пилотный администратор' --project-id 10 --role admin
.venv/bin/python scripts/pilot_users.py create --login pilot_analyst --full-name 'Пилотный аналитик' --project-id 10 --role analyst
.venv/bin/python scripts/pilot_users.py create --login pilot_viewer --full-name 'Пилотный наблюдатель' --project-id 10 --role viewer
.venv/bin/python scripts/pilot_users.py grant --login pilot_analyst --project-id 10 --role analyst
.venv/bin/python scripts/pilot_users.py password --login pilot_analyst
.venv/bin/python scripts/pilot_users.py disable --login pilot_admin
.venv/bin/python scripts/pilot_users.py disable --login pilot_analyst
.venv/bin/python scripts/pilot_users.py disable --login pilot_viewer
exit
```

Последние три команды отключения выполнять после приёмки. Пароли вводятся интерактивно, выдаются через менеджер паролей. grant заменяет членство пользователя в указанном проекте одной ролью; другие проекты не затрагивает. При смене пароля и отключении удаляются сессии. Роль admin — проектная, не предполагается глобальное администрирование. Для запуска с ПК разработчика использовать согласованную тестовую БД и безопасно переданный env. Если app_api не имеет необходимых прав управления учётками, использовать согласованную ведущим административную роль через отдельный временный env. Не выдавать app_api DDL-права.

## Приёмка и merge

Создать feature/deploy-app-vm от актуального main. Малые коммиты: зависимости, настройки, unit/Caddy, инструкция, пользователи. Провести установку на чистой Ubuntu 24.04/WSL2 с systemd и отдельной PostgreSQL. После merge feature/postgres-pool в main обновить ветку, пересоздать venv, повторить проверки. Запустить python -m pytest -q в dev-окружении (pytest.ini ограничивает сбор тестов каталогом tests; server_auth_test.py — ручной PostgreSQL harness) и review второго разработчика. Заполнить ACCEPTANCE.md по факту. Не утверждать, что тесты пройдены, если они не запускались.
