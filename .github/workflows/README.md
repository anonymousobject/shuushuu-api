# GitHub Actions Workflows

This directory contains CI/CD workflows for the Shuushuu API project.

## Workflows

### **CI** (`ci.yml`) - Comprehensive Pipeline ⭐

**The single, consolidated workflow for all CI/CD needs**

Runs on every push and pull request to `main` and `dev` branches.

**Jobs:**
1. **Lint & Format Check** - Code quality checks
   - Ruff linting (`ruff check`)
   - Ruff formatting (`ruff format --check`)
   - mypy type checking (continue-on-error: true)

2. **Tests** - Full test suite against Postgres
   - Postgres 18 service container (tmpfs data dir)
   - pytest with xdist, one database per worker
   - Schema-sync check (models vs the alembic chain)

3. **Security Scan** - Vulnerability scanning
   - pip-audit package check
   - Trivy filesystem scanner
   - SARIF upload to GitHub Security tab
   - CRITICAL and HIGH severity only

**Typical run time:** ~3-5 minutes

### **Image Scan** (`image-scan.yml`)

Trivy scan of every image `docker-compose.prod.yml` pulls from a registry, one
job per image.

Runs weekly, on demand, and on pull requests that change the compose file
(which includes Dependabot's MediaWiki bumps, configured in
`.github/dependabot.yml`).

- Fails on CRITICAL and HIGH findings that have a fix available, except on
  pull requests, where it lists them in the job log and passes
- Uploads SARIF to the GitHub Security tab (not on pull requests), one
  category per image with the tag left out, so a version bump replaces the old
  tag's alerts
- Does not cover the images compose builds; see Image Build below for api and arq-worker
- Scans what the registry serves for each pinned tag, not the copy prod pulled

### **Image Build** (`image-build.yml`)

Builds the api image (arq-worker runs the same one) from `Dockerfile`, scans it
with Trivy, and on merges to `main` pushes it to
`ghcr.io/anonymousobject/shuushuu-api`, tagged with the full commit SHA and
`main`.

Runs on every push to `main`, weekly, on demand, and on pull requests that
change the Dockerfile or the dependencies.

- Prod does not pull these images yet; `make prod-deploy` still builds on the host
- Fails on fixable CRITICAL and HIGH findings on the weekly and manual runs only;
  pull requests and merges list them in the job log and pass
- Uploads SARIF to the GitHub Security tab (not on pull requests)
- Weekly and manual runs build without the layer cache, so the scan sees the
  Debian packages a fresh build would install
- Does not cover frontend (built from the frontend repo), nginx or iqdb

## Key Features

### Required Environment Variables

The test job sets all required environment variables:

```yaml
env:
  SECRET_KEY: test-secret-key-for-ci-only-not-for-production-use-min-32-chars
  # Same URL for app-level and test engines so nothing reaching
  # AsyncSessionLocal picks the wrong backend.
  DATABASE_URL: postgresql+asyncpg://shuushuu:shuushuu_ci_password@127.0.0.1:5432/shuushuu_test
  TEST_DATABASE_URL: postgresql+asyncpg://shuushuu:shuushuu_ci_password@127.0.0.1:5432/shuushuu_test
  ENVIRONMENT: development
  DEBUG: "True"
  REDIS_URL: redis://localhost:6379/0
```

### Database Service

Tests run against a real Postgres database using GitHub Actions service containers:

```yaml
services:
  postgres:
    image: postgres:18
    env:
      POSTGRES_USER: shuushuu
      POSTGRES_PASSWORD: shuushuu_ci_password
      POSTGRES_DB: shuushuu_test
    ports:
      - 5432:5432
    options: >-
      --health-cmd="pg_isready -U shuushuu -d shuushuu_test"
      --health-interval=10s
      --health-timeout=5s
      --health-retries=5
      --tmpfs /var/lib/postgresql:rw
```

### UV Package Manager

All workflows use `uv` for fast, reliable dependency management:

```yaml
- name: Install uv
  uses: astral-sh/setup-uv@v4
  with:
    enable-cache: true
    cache-dependency-glob: "uv.lock"

- name: Install dependencies
  run: uv sync --frozen --all-groups
```

Benefits:
- ⚡ Fast installation (~10-20 seconds)
- 🔒 Deterministic with `uv.lock`
- 💾 Caching enabled for faster subsequent runs

### Ruff Configuration

Ruff respects the `extend-exclude` configuration in `pyproject.toml`:
- Tests directory (`tests/`)
- Documentation (`docs/`)
- Scripts (`scripts/`)
- Root-level test files (`test_*.py`)

This ensures consistent linting behavior across:
- Local development (`uv run ruff check`)
- Pre-commit hooks
- CI/CD pipeline

### Matrix Strategy

The test job runs on Python 3.14 only; there is no matrix.

## Local Testing

### Run tests locally with the same environment

```bash
# Run tests with pytest
uv run pytest tests/ -v --tb=short --maxfail=5

# Run linting
uv run ruff check

# Run formatting check
uv run ruff format --check

# Run type checking
uv run mypy app/
```

### Test CI workflow locally with act

You can test the CI workflow locally using [act](https://github.com/nektos/act):

```bash
# Install act (macOS)
brew install act

# Run the entire CI workflow
act pull_request

# Run specific job
act -j lint
act -j test
```

## Workflow Status Badges

Add these badges to your `README.md`:

```markdown
![CI](https://github.com/YOUR_USERNAME/shuushuu-api/workflows/CI/badge.svg)
```

## Troubleshooting

### Tests fail with "Field required" errors

This means required environment variables are missing:
- `SECRET_KEY`
- `DATABASE_URL`

**Solution:** Ensure the workflow file has all required env vars set in the "Run tests" step.

### Tests fail with database connection errors

1. Check the Postgres service health in workflow logs
2. Verify `TEST_DATABASE_URL` is set correctly
3. Ensure the health check passes before tests run

### Ruff checking excluded directories

If Ruff is checking `tests/`, `docs/`, or `scripts/`:
1. Verify `pyproject.toml` has `extend-exclude` configured
2. Ensure the workflow doesn't explicitly pass paths to ruff (just `ruff check`, not `ruff check app/ tests/`)
3. Clear the ruff cache: `uv run ruff clean`

### Slow workflow execution

1. Check if dependency cache is working (should see "Cache restored" in logs)
2. Consider using matrix strategy to parallelize tests
3. Review if all test dependencies are necessary

### Type checking failures (mypy)

Type checking is set to `continue-on-error: true` initially. Once your codebase is fully typed:

```yaml
- name: mypy - Type check
  run: uv run mypy app/
  # Remove this line to make type errors fail CI:
  # continue-on-error: true
```

### Security scan fails

The Trivy action version must match exactly:
- ✅ Correct: `aquasecurity/trivy-action@0.33.1`
- ❌ Wrong: `aquasecurity/trivy-action@v0.33.1`

## GitHub Repository Settings

### Branch Protection Rules

Recommended settings for `main` and `dev` branches:

1. Go to Settings → Branches → Add branch protection rule
2. Configure:
   - ✅ Require status checks to pass before merging
   - ✅ Require branches to be up to date before merging
   - Select status checks: `Lint & Format Check`, `Tests`, `Security Scan`
   - ✅ Require conversation resolution before merging
   - ✅ Do not allow bypassing the above settings

### Secrets (for future use)

For production deployments, add these secrets in repository settings:

- `CODECOV_TOKEN` - For code coverage reporting
- `DOCKER_USERNAME` / `DOCKER_PASSWORD` - For Docker registry
- Production database credentials (if needed)

## Architecture Decisions

### Why one consolidated workflow?

**Previously:** Had separate `ci.yml` and `test.yml` workflows
**Now:** Single `ci.yml` with multiple jobs

**Benefits:**
- ✅ No duplicate runs (saves GitHub Actions minutes)
- ✅ Single source of truth for CI configuration
- ✅ Easier to maintain and update
- ✅ Clear job dependencies and workflow
- ✅ Better resource utilization

If you need separate workflows in the future, consider:
- `ci.yml` - Fast checks on every PR (lint + quick tests)
- `extended-tests.yml` - Comprehensive tests on specific events
- `deploy.yml` - Deployment workflows

## Next Steps

1. ✅ **Branch protection enabled** - Require CI to pass before merging
2. **Add code coverage** - Track test coverage over time with pytest-cov
3. **Deployment workflow** - Auto-deploy to staging/production
4. **Release workflow** - Automate versioning and releases

## References

- [GitHub Actions Documentation](https://docs.github.com/en/actions)
- [UV Documentation](https://docs.astral.sh/uv/)
- [Service Containers](https://docs.github.com/en/actions/using-containerized-services)
- [Ruff Configuration](https://docs.astral.sh/ruff/configuration/)
- [Trivy Action](https://github.com/aquasecurity/trivy-action)
