# Backend regression tests

From the repository root, with a Python virtual environment activated, run

```sh
python -m pip install -r backend/requirements-dev.txt
python -m pytest backend/tests -q
```

The default suite starts the FastAPI app against an isolated in-memory SQLite database with foreign keys enabled. It overrides the application database URL and API keys and uses test doubles for external services. The concurrent join test requires PostgreSQL and is skipped on SQLite.

## PostgreSQL

Set `VIBESYNCER_TEST_POSTGRES_URL` explicitly to a dedicated **local** PostgreSQL test database and repeat the same pytest command. The role must be able to create schemas. The fixture creates a unique schema for each database test and drops only that schema after the test.

```sh
VIBESYNCER_TEST_POSTGRES_URL=postgresql://localhost/vibesyncer_test python -m pytest backend/tests -q
```

The suite covers concurrent nickname registration, rollback, removal of participants, WebSocket revocation and sync, chat ordering and payloads, playback ordering, provider routing, mocked AI requests and connection release during external calls. It does not exercise live third-party APIs or a hosted Supabase instance.
