# Collect numbers into data.json. `just gather fast` keeps the last Lighthouse scores (saves ~10 min).
gather mode="":
    uv run gather.py {{ if mode == "fast" { "--no-lighthouse" } else { "" } }}

# Render data.json into img/ and README.md (preview.html to look at it locally).
build:
    uv run build.py

# Gather, then build: what the weekly Action runs.
refresh mode="": (gather mode) build
