---
name: validate-stack
description: Run the stack-spec local validator on this repository (files, komuta.yaml shape, placeholders, secret leak scan) and fix what it reports. Use before committing, publishing or deploying.
---

# Validate the stack

Required: the `komuta-stack-spec` repository (its path is `<stack-spec>` below) and PyYAML.

```bash
python -m pip install -r <stack-spec>/requirements.txt      # PyYAML only
python <stack-spec>/tools/validate_stack.py .                # this repo
python <stack-spec>/tools/validate_stack.py komuta.yaml      # manifest only
python <stack-spec>/tools/validate_stack.py . --strict       # warnings count as errors too
python <stack-spec>/tools/validate_stack.py . --format json  # machine-readable output
```

- Working manifests named `komuta.<name>.yaml` (for example `komuta.mt5-panel.yaml`) next to `komuta.yaml` are picked up by the validator when you run it on the repo root (`.`); to check one file give its path. They are validated and secret-scanned like `komuta.yaml`.
- `komuta.yaml` sets `UI_AUTH=auto` as the default (Komuta identity when the edge forwards it, otherwise the panel password); do not change it to `off`.
- At the end of the output you must see `GECTI: 0 hata, ...`; exit code 0.
- `<...>` placeholders are accepted with `--allow-placeholders` only for templates/examples; do not use them in a repo that will be published.
- Placeholder rule for the Komuta console (it asks for open values before creating a plan): do not put `<...>` in a comment at the end of a value line (it would be asked by mistake; use `{name}` or plain words), and do not use a placeholder with non-ASCII letters or a `/` (the console does not ask for it). Full comment lines are not scanned. Details: `deploy-to-komuta`.
- If the secret scan reports a finding, delete the value from the file and provide it on Komuta with `secrets` + `valueFrom.secret`; if it was committed to history, rotate the secret.
- Then the tests: `python -m pytest -q tests` and the bridge/plugin state: `python -m stack_kit doctor`.

This is a local pre-check; for Komuta's own validation move on to the `deploy-to-komuta` skill.
