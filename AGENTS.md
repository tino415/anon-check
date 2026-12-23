# AGENTS.md

`anon-check` reads text on stdin and reports personal data by position (`line:col len TYPE score`), never by value, or masks it with typed tokens (`--mask`). `--csv` does the same per cell, and `--xlsx` per cell of an Excel workbook (`sheet:row:column:col`), whose `--mask` writes the masked workbook. `--only` keeps the named types. Exit 0 clean, 1 findings, 2 error.

## Layout

- `src/anon_check/`: the filter; rules in `rules.py`, the model adapters in `models.py`, the workbook reader and writer in `workbook.py`
- `bin/anon-check`: the podman wrapper, no network, read-only, no capabilities
- `bin/anon-check-build`: builds the image with the first model of `models.tsv`; the only step with network
- `bin/eval`: builds an image per candidate in `models.tsv` and prints its recall per language
- `nix/anon-check.nix`: the package that puts both commands on PATH
- `constraints.txt`: the library versions every image installs; the `pip freeze` of the last working app image, replaced whole by a new freeze, never edited by hand

## Rules

- The gate is `bin/test`; there is no CI. Report its result as `gate passed at <sha>`.
- The repo holds only synthetic data. Never commit a real name, number or document, not even in a test.
- Output never carries a found value, on stdout or stderr.
- No Presidio and no spaCy in the image.
- Say a model's weight size before downloading it; nothing over 1 GB without the owner's yes.
