# My Workflows Template

Lean template to bundle private BPMN assets and Python helpers into the Actidoo Workflow Engine. The package metadata is intentionally minimal because it's meant to be copied and baked into Docker images, not published.

## What's inside

- Minimal `pyproject.toml` defining the `myworkflows` package and entry point `actidoo_wfe.workflow_providers`.
- `src/myworkflows/providers.py` registers the packaged workflows with the engine.
- `src/myworkflows/workflows/CustomerOnboarding` contains a sample workflow: sales enters a customer, the back office checks it. It has two lanes, a form per user task, a service function in its workflow module and a German translation in `i18n/`; `tests/test_customer_onboarding.py` tests it.
- `src/myworkflows/pages.py` defines a sample page with its data source and its area in the menu: inputs, tabs, a table with the course of the selected onboarding, key figures, charts and a follow-up workflow per record. `src/myworkflows/i18n/` holds the German translation of its labels; `tests/test_pages.py` tests the page.
- `docker/runtime/Dockerfile` layers this extension onto the official engine image.
- `.devcontainer/` and `.github/workflows/build-extension.yml` are optional convenience tooling (editable install in devcontainer, CI image build). The devcontainer consumes the shared base image from this project's container registry (default: `ghcr.io/<owner>/<repo>-devcontainer`; set `WFE_TAG` to pin a tag).
- `conftest.py` enables the shared `actidoo_wfe.testing.pytest_plugin` fixtures (DB lifecycle, cache reset, mail mocking) and mirrors the engine’s test setup (sets the `sys._called_from_test` flag, runs the venusian scanner, and cleans storage) so you can test your workflows easily.

## Add your workflows

1. Create `src/myworkflows/workflows/<WorkflowName>/`.
2. Drop your BPMN/form/JSON files there; add Python helpers in `__init__.py` if needed.
3. Install locally with `pip install --editable .` or let the Docker build copy and install the package.

## Translate the texts

Two catalogs translate the sample. The workflow has its own in `workflows/CustomerOnboarding/i18n/`, with the names of the process, its lanes and tasks and the labels of its forms. The labels of the data source, the page and the area are in the catalog `myworkflows`, which `pages.py` registers and names with `catalog=`.

After changing a label, bring the files up to date and translate the new entries in the `.po` files:

```bash
python -m actidoo_wfe.cli i18n extract CustomerOnboarding
python -m actidoo_wfe.cli i18n update CustomerOnboarding de
python -m actidoo_wfe.cli i18n extract-catalog myworkflows
python -m actidoo_wfe.cli i18n update-catalog myworkflows de
```

## Build and run

```bash
docker build -f docker/runtime/Dockerfile -t myworkflows:dev .
docker run --rm \
  -e BASE_URL=https://example.com \
  -e FRONTEND_PATH=/wfe/ \
  -e API_PATH=/api/ \
  myworkflows:dev
```

`BASE_IMAGE` in `docker/runtime/Dockerfile` (and in `.github/workflows/build-extension.yml`) points to the upstream engine image; adjust it to the version you want to extend.

## Test your workflows

- Install the package in editable mode: `pip install -e .`
- Add tests under `tests/` and use the fixtures from `actidoo_wfe.testing.pytest_plugin` (already enabled by `conftest.py`).
- Run `pytest` to execute your workflow tests with the shared database/cache/mail test helpers.
