# Djangonaut Space - development helpers
# Requires: https://github.com/casey/just

django := "docker compose exec django"

# Name of the migrated template database Postgres clones for Playwright test
# database creation instead of replaying every migration (see indymeet/settings.py).
test_db_template := "template_wagtail_indymeet_test"
django_playwright := "docker compose exec -e TEST_DB_TEMPLATE=" + test_db_template + " django"

# List all available commands (default when running bare `just`)
[default]
list:
    @just --list

# Start all services in the background, removing any orphan containers.
[group('services')]
up:
    docker compose up -d --remove-orphans

# Start all services with file watching, streaming build/sync output in the foreground.
[group('services')]
watch:
    docker compose up --watch --remove-orphans

# Stop all services
[group('services')]
down:
    docker compose down

# Follow Django and worker logs
[group('services')]
logs:
    docker compose logs -f django worker scheduler

# Open the Mailpit inbox that catches emails sent in development
[group('services')]
mail:
    python3 -m webbrowser http://localhost:8025

# Open a Django shell
[group('django')]
shell:
    {{django}} uv run --with ipython python manage.py shell_plus

# Create a superuser
[group('django')]
superuser:
    {{django}} uv run python manage.py createsuperuser

# Run database migrations
[group('database')]
migrate *args:
    {{django}} uv run python manage.py migrate {{args}}

# Show database migration sql
[group('database')]
sqlmigrate *args:
    {{django}} uv run python manage.py sqlmigrate {{args}}

# Create new migrations
[group('database')]
makemigrations *args:
    {{django}} uv run python manage.py makemigrations {{args}}

# Open a database shell
[group('database')]
dbshell:
    {{django}} uv run python manage.py dbshell

# Create a demo session
[group('django')]
bootstrap_session:
    {{django}} uv run python manage.py generate_sample_session

# Bootstrap a Discord server
[group('django')]
bootstrap_discord:
    {{django}} uv run python manage.py bootstrap_discord_server

# Build/refresh the migrated template database used to speed up Playwright test database
# creation. Skips the rebuild when the template already reflects every migration, so it's
# safe to run unconditionally; test-playwright/test-playwright-headed do this automatically.
[group('testing')]
build-test-db-template *args:
    {{django_playwright}} uv run python manage.py build_test_db_template {{args}}

# Run all tests (excluding Playwright)
[group('testing')]
test *args:
    {{django}} uv run pytest -n auto --dist loadscope {{args}}

# Report the slowest tests (excluding Playwright) before optimizing the suite.
[group('testing')]
test-profile *args:
    {{django}} uv run pytest -n auto --dist loadscope --durations=50 --durations-min=0 {{args}}

# Install Playwright browsers and run Playwright tests
[group('testing')]
test-playwright *args:
    {{django}} uv run playwright install --with-deps
    just build-test-db-template {{ if args =~ '--create-db' { "--force" } else { "" } }}
    {{django_playwright}} uv run pytest -m playwright -n auto {{args}}

# Run Playwright tests in headed mode (visible browser)
[group('testing')]
test-playwright-headed *args:
    just build-test-db-template {{ if args =~ '--create-db' { "--force" } else { "" } }}
    {{django_playwright}} uv run pytest -m playwright --headed {{args}}

# Install Tailwind dependencies
[group('frontend')]
tailwind-install:
    {{django}} uv run python manage.py tailwind install

# Start Tailwind CSS watcher
[group('frontend')]
tailwind-start:
    {{django}} uv run python manage.py tailwind start

# Dump database fixtures (excludes system tables)
[group('database')]
dumpdata:
    {{django}} uv run python manage.py dumpdata \
        --natural-foreign --indent 2 \
        -e contenttypes \
        -e auth.permission \
        -e wagtailcore.groupcollectionpermission \
        -e wagtailcore.grouppagepermission \
        -e wagtailimages.rendition \
        -e sessions \
        -e admin \
        -e wagtailsearch.indexentry \
        -e accounts.userprofile \
        -o fixtures/data.json

# Load fixtures
[group('database')]
loaddata:
    {{django}} uv run python manage.py loaddata fixtures/data.json

# Add a main dependency
[group('dependencies')]
add package:
    {{django}} uv add {{package}}

# Add a dev dependency
[group('dependencies')]
add-dev package:
    {{django}} uv add --group dev {{package}}

# Add a test dependency
[group('dependencies')]
add-test package:
    {{django}} uv add --group test {{package}}

# Upgrade all dependencies
[group('dependencies')]
upgrade:
    {{django}} uv lock --upgrade

# Upgrade a specific package
[group('dependencies')]
upgrade-package package:
    {{django}} uv lock --upgrade-package {{package}}

# Run pre-commit hooks on all files
[group('linting')]
lint:
    {{django}} uv run pre-commit run --all-files

# Run zizmor security checks on GitHub Actions workflows
[group('linting')]
zizmor:
    uvx zizmor .github/workflows/

# Collect static files
[group('django')]
collectstatic:
    {{django}} uv run python manage.py collectstatic --no-input
