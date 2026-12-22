# Collect numbers into data.json. `just gather fast` keeps the last Lighthouse scores (saves ~10 min).
gather mode="":
    uv run gather.py {{ if mode == "fast" { "--no-lighthouse" } else { "" } }}

# Render data.json into img/ and README.md (preview.html to look at it locally).
build:
    uv run build.py

test *args:
    uv run --no-project --with pytest==9.2.0 --with pytest-cov==7.1.0 --with fonttools==4.69.1 --with brotli==1.2.1 pytest -q {{ args }}

# Gather, then build: what the weekly Action runs.
refresh mode="": (gather mode) build
