#!/bin/sh
# Install adapters and their dependencies into the application venv.
#
# Usage:
#   install.sh                           Install every wheel in the landing zone.
#   install.sh --editable-directory DIR  Install every adapter under DIR as editable.
set -eu

wheels_dir="$(dirname "$0")/wheels"
api_dir="$(dirname "$0")/.."
application_venv_python="$api_dir/.venv/bin/python"
constraints_txt="$(dirname "$0")/constraints.txt"
adapter_requirements_temp_txt="$wheels_dir/.adapter-requirements-temp.txt"
ivaas_constraints_temp_txt="$wheels_dir/.ivaas-constraints-temp.txt"
install_mode="wheels"

# Build one requirements file so uv resolves every adapter together in either mode.
trap 'rm -f "$adapter_requirements_temp_txt" "$ivaas_constraints_temp_txt"' EXIT
: > "$adapter_requirements_temp_txt"

if [ "$#" -eq 0 ]; then
    for adapter_wheel in "$wheels_dir"/*.whl; do
        [ -f "$adapter_wheel" ] || continue
        printf '%s\n' "$adapter_wheel" >> "$adapter_requirements_temp_txt"
    done
elif [ "$#" -eq 2 ] && [ "$1" = "--editable-directory" ]; then
    install_mode="editable"
    adapter_sources_directory="$2"
    if [ ! -d "$adapter_sources_directory" ]; then
        echo "adapter source directory not found: $adapter_sources_directory" >&2
        exit 1
    fi
    for adapter_source in "$adapter_sources_directory"/*/; do
        [ -f "$adapter_source/pyproject.toml" ] || continue
        printf -- '--editable %s\n' "$adapter_source" >> "$adapter_requirements_temp_txt"
    done
else
    echo "usage: $0 [--editable-directory DIR]" >&2
    exit 2
fi

if [ ! -s "$adapter_requirements_temp_txt" ]; then
    if [ "$install_mode" = "editable" ]; then
        echo "no adapter packages found under: $adapter_sources_directory" >&2
        exit 1
    fi
    exit 0
fi

# Export IVaaS's locked versions as constraints for adapters to install against
# --locked: fail if uv.lock does not match pyproject.toml, instead of exporting stale pins
# --no-dev: dev dependencies not relevant for adapter installation
# --no-hashes: omit integrity hashes; versions stay exact pins (constraints install nothing, so hashes add nothing)
# --no-emit-workspace: leave out workspace packages like ivaas-core, already installed in the venv
# --quiet, --output-file: write constraints to the temporary file
uv export --project "$api_dir" --locked --no-dev --no-hashes --no-emit-workspace \
    --quiet --output-file "$ivaas_constraints_temp_txt"

# --no-sources: ignore adapters' development-only [tool.uv.sources] entries and resolve from
# their standard package metadata, exactly as a wheel install does. Separate adapter repositories may use
# a Git source for standalone ivaas-core development, but this venv already has the workspace core.
# --constraint: all constraint files apply together; the install fails where any conflict.
# --requirements: install every wheel or editable adapter in one resolver run so conflicts fail.
uv pip install --python "$application_venv_python" \
    --no-sources \
    --constraint "$ivaas_constraints_temp_txt" \
    --constraint "$constraints_txt" \
    --requirements "$adapter_requirements_temp_txt"
# Audit the whole venv: fail if any package is left with unsatisfied declared dependencies
uv pip check --python "$application_venv_python"
