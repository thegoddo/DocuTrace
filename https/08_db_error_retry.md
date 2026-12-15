# 08: "After a database error, a caller can retry safely"

This one can't be shown with curl against a healthy server, because you'd have to break the database mid-request. Show it with the test instead:

```bash
uv run pytest -v tests/test_events.py::test_db_error_rolls_back_and_retry_succeeds
```

What the test does:

1. It makes `COMMIT` fail with `OperationalError`, as if the connection dropped at the worst moment.
2. It asserts that **nothing** survived: no event row, no revision row, no document row.
3. It sends the same event again and gets `applied`.

Over HTTP, the client sees `503 {"status":"error","error":"database_unavailable","retryable":true}` for step 1, and `200 applied` when it resends.
