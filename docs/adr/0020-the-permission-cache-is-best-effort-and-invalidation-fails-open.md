# The permission cache is best-effort, and invalidation fails open

User permissions are cached in Redis for `PERMISSION_CACHE_TTL` (300s) by
`app/core/permission_cache.py`. The database is the source of truth, and a
Redis error never fails a request. On the read path
(`get_cached_user_permissions`) an error is logged as
`permission_cache_redis_error` and treated as a miss, so the permissions are
loaded from the database; a failed store is skipped. On invalidation
(`invalidate_user_permissions`, and `invalidate_group_permissions` through it)
an error is logged at ERROR as `permission_cache_invalidation_failed` and the
admin action that triggered it still succeeds.

Before this, any `RedisError` propagated. With Redis unreachable every
logged-in request returned 500, because `/users/me`, the image page and the
feed all check permissions through the cache, while logged-out visitors were
mostly unaffected (api#418). The feed caches had already been made best-effort
the same way (api#416).

## Considered Options

- **Fail closed on invalidation** (the previous behaviour) was rejected because
  it protects nothing. Every invalidate call in `app/api/v1/admin.py` runs
  after `db.commit()`, so by the time the delete fails the permission change is
  already applied. Raising turns a completed action into a 500 and leaves the
  cache exactly as stale as failing open does.
- **Invalidate before commit, and abort the change if Redis is down** would
  make a revoke impossible during an outage, which is the wrong direction for a
  security action, and reopens a window where a concurrent request re-caches
  the old grant between the delete and the commit.
- **Not caching at all while Redis is down** is what the read path now does.
  It costs the permission queries on every logged-in request for the length of
  the outage, which the database absorbs.

## Consequences

- A revoked permission can stay in effect for up to `PERMISSION_CACHE_TTL`
  after Redis returns, and only if the old cache entry survived the outage (a
  network partition, or a restart that reloads the entry from disk). If Redis
  lost its data the entry is gone and the revoke is immediate. Raising the TTL
  widens this window, so the two are one decision.
- `permission_cache_invalidation_failed` is the signal that such a window may
  be open; it carries the `user_id`. Nothing retries the invalidation.
- The admin who made the change is not told the cache could not be cleared.
  The response reports the database change, which did happen.
- Other Redis-backed features are not covered by this decision. Each one
  decides for itself whether an outage means a miss or an error.
