# Локальный PostgreSQL

`scripts/prepare_postgres_for_app.sql` — канонический идемпотентный скрипт для чистой и существующей БД. Совместимое имя `scripts/prepare_postgres_for_app_fixed.sql` подключает канонический файл.

Для локального Docker-стенда (PostgreSQL 16 + pgvector):

```powershell
$env:POSTGRES_PASSWORD = "local-dev-only"
docker compose up -d
$env:DOCANALYZER_DATABASE_URL = "postgresql://doc:local-dev-only@127.0.0.1:55432/docanalyzer"
psql $env:DOCANALYZER_DATABASE_URL -v ON_ERROR_STOP=1 -f .\scripts\prepare_postgres_for_app.sql
python -c "from api.app import create_app; from core.db import close_all_pools; create_app(); close_all_pools(); print('app ok')"
```

Скрипт создаёт таблицы приложения и пустые таблицы авторизации; он не создаёт пользователей, проекты или роли. Создайте пользователя через `python scripts/create_user.py --login pilot --full-name "Pilot User"`, затем при необходимости добавьте его в существующий проект командой `scripts/pilot_users.py`.

Для проверки legacy-схемы повторно запустите SQL-файл и убедитесь, что у `chunks.document_id` снят `NOT NULL`, если приложение использует `doc_id`. Вставка новых записей выполняется через `doc_id`. Поля `documents.title` и `documents.doc_date` входят в обязательную схему приложения. У `chunks.tsv` в новой схеме generated-вычисляемая колонка; скрипт заполняет `tsv` только если в старой схеме это обычная колонка.

Демо-архив можно создать командой `python scripts/make_demo_archive.py`, обработать через приложение и проверить результат:

```powershell
psql $env:DOCANALYZER_DATABASE_URL -c "SELECT count(*) AS documents FROM documents; SELECT count(*) AS chunks FROM chunks;"
```

Для чистой проверки используйте отдельную тестовую БД или Docker volume. Не удаляйте volume и не запускайте подготовку на БД с важными данными без резервной копии. Указанный пароль — только пример для локального контейнера; замените его на свой и не используйте его в production.

Предел длины входа модели эмбеддингов задаётся через `llm.embed_max_chars` (по умолчанию 6000). Батчи с HTTP 413 делятся на меньшие; отдельные проблемные фрагменты пропускаются и учитываются в журнале приложения. Пропущенные фрагменты остаются без вектора и доступны в полнотекстовом поиске.
