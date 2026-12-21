# Пилотные пользователи (один общий архив)

Используйте отдельную локальную БД. Старые рабочие API не фильтруют данные по project_id; это ограниченный пилот, а не многопроектная изоляция. Обе роли `pilot_admin` и `pilot_analyst` имеют одинаковый полный доступ к рабочему архиву (включая изменения, если серверная политика разрешает). Не выдавайте их недоверенным пользователям. Роль в другом проекте не даёт доступ. Управление учётками остаётся через CLI.

## Подготовка
В WSL, macOS или Linux из корня репозитория активируйте своё виртуальное окружение (`.venv` или `venv`), задайте `DOCANALYZER_DATABASE_URL` интерактивно (`read -rsp 'Local PostgreSQL URL: ' DOCANALYZER_DATABASE_URL; printf '\n'; export DOCANALYZER_DATABASE_URL`). Не коммитьте URL, пароли и `config/settings.local.yaml`.

```bash
psql "$DOCANALYZER_DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/prepare_postgres_for_app.sql
psql "$DOCANALYZER_DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/seed_pilot_rbac.sql
```
Повторите вторую команду: seed должен завершиться без ERROR и вернуть тот же ID. Seed не создаёт пароли и учётки. Запишите выведенный `pilot_project_id` (не предполагайте, что он равен 1). В `config/settings.local.yaml` добавьте в существующий блок auth:

```yaml
auth:
  mode: required
  legacy_operator_login: ""
  pilot_project_id: 1 # замените на фактический ID из seed
  expose_docs: false
```
Без положительного целочисленного `pilot_project_id` пилотный доступ закрыт. Архивированный проект также закрывает доступ. Legacy-оператор остаётся запасным путём и не требуется для пилотных логинов.

## Учётки
```bash
read -rp 'Pilot project ID: ' PILOT_ID
python scripts/pilot_users.py create --login pilot_admin --full-name 'Pilot Admin' --project-id "$PILOT_ID" --role pilot_admin
python scripts/create_user.py --login pilot_analyst --full-name 'Pilot Analyst' --project-id "$PILOT_ID" --role pilot_analyst
python scripts/create_user.py --login pilot_no_member --full-name 'No membership'
```
Пароли вводятся интерактивно, минимум 12 символов. Для существующей учётки используйте `python scripts/pilot_users.py grant --login pilot_analyst --project-id "$PILOT_ID" --role pilot_analyst`. Смена роли заменяет членство в указанном проекте.

```bash
python scripts/pilot_users.py password --login pilot_analyst
python scripts/pilot_users.py disable --login pilot_analyst
```
Обе операции отзывают сессии. Отключённый пользователь больше не входит.

## Проверка и диагностика
Запустите сервис по DEPLOY_APP_VM.md. В отдельных браузерных сессиях войдите admin и analyst: `/api/meta`, `/api/status`, `/api/documents` и POST `/api/ask` должны быть доступны. Пользователь без членства получает 403; без cookie — 401. В general скрыты «Факты и ревью», «Логистика и системы», «Отчёт»; в RMS они возвращаются. Выход возвращает форму входа.

При «Рабочий раздел недоступен» проверьте `/api/auth/me` (401 — повторный вход), `/api/meta`, `/api/status`, активность проекта, фактический ID в YAML, членство `project_members`, роль и разрешение `pilot.workspace.full` в `role_permissions`. Перезапустите сервис после изменения YAML. Не обходите 403 через назначение legacy каждому пользователю. `server.heavy_jobs: false` по-прежнему запрещает тяжёлые операции.

## Автоматизированный HTTP-прогон локального сервера

После запуска по DEPLOY_APP_VM.md, при пустом legacy-логине, `auth.expose_docs: false` и обработанном демо-архиве, во втором терминале:

```bash
read -rp 'Pilot project ID: ' PILOT_ID
python scripts/check_pilot_local.py --project-id "$PILOT_ID" --require-hits
```

Скрипт интерактивно запрашивает пароли трёх уже созданных учёток, не меняет БД кроме обычных входов/выходов и связанных событий аудита. Проверяет два независимых сеанса, health/401/403, доступ к архиву и обоим профилям поиска, закрытые docs и logout. Для проверки пустого архива опустите `--require-hits`; для окончательной приёмки нужен непустой демо-архив. Режимы интерфейса и форму входа проверьте отдельно в браузере. Опциональный браузерный тест: установите `playwright`, Chromium, затем `RUN_BROWSER_TESTS=1 python -m pytest -q tests/test_pilot_browser.py` (для системного Chromium задайте `CHROMIUM_PATH`).

Если в архиве исходников есть `.env`, локальные журналы или PID-файлы, не переносите их в коммит. `.gitignore` защищает только неотслеживаемые файлы: отдельно проверьте `git ls-files .env` и согласуйте удаление из Git и замену секретов, если файл уже отслеживается и содержит действующие данные.

### Особенности Docker Desktop

При запуске приложения внутри Ubuntu-контейнера выполняйте HTTP smoke из второго терминала **внутри того же контейнера** (`docker exec -it docanalyzer-rehearsal bash`, затем `source /opt/docanalyzer-venv/bin/activate`). Запрос через опубликованный порт хоста может получить 403 из-за обязательного HTTPS. Не отключайте защиту; браузерную проверку выполните при нативном запуске либо через доверенный HTTPS. См. DEPLOY_APP_VM.md. Смена пароля и отключение выше — административные операции; выполняйте их только для согласованных тестовых учёток, после завершения smoke.
