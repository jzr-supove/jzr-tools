---
name: jzr-data
description: Run the jzr command line for data files and secrets. Convert between JSON, YAML, CSV, TOML and Excel (reads and writes .xlsx without openpyxl scripts); decode a JWT and check its times and HMAC signature; compare the keys of .env files or make a .env.example.
---

# jzr-data

Part of jzr, a command-line tool for everyday file and machine jobs. If `jzr` is not found, run it as `uvx --from jzr-tools jzr <command>` (needs uv), or ask the user to install it (`uv tool install jzr-tools`).

## Commands

Each line is a command with its own arguments and options, then what it does. Run `jzr <command> -h` only when an option's meaning is not clear; `reference/<group>.md` has worked examples.

### data
- `jzr data convert [FILE] --from [json|jsonl|yaml|csv|toml|xlsx] --to [json|jsonl|yaml|csv|toml|xlsx] --delimiter [,|;|tab||] --no-header --header-row N --types --nest --sheet NAME --indent N --minify` - Convert data between JSON, YAML, CSV, TOML and Excel.
### env
- `jzr env compare [A] [B] --values --json` - Show the keys only in A (default .env.example) or only in B (default .env).
- `jzr env example [FILE] --copy` - Print the keys of FILE (default .env) as KEY= lines for a .env.example.
### tools
- `jzr jwt [TOKEN] --secret-env NAME --secret-file FILE --require-valid --json` - Decode a JWT and check its times and HMAC signature.

## Rules

- `jzr data convert` reads CSV cells as text; `--types` makes numbers, true/false and empty cells real values, which Excel and JSON output need for real numbers.
- `jzr data convert` prints text formats to stdout; `-o FILE` writes a file instead. Excel output is always a file, `-o FILE` or `<name>.xlsx` beside the source: never redirect it with `>`. Its `wrote ...` line counts the rows and the number and text cells, so there is no need to convert back to check.
- Use `--json` where a command has it, to read results by program.
- Exit codes: 0 all went well, 1 something failed, 2 wrong usage. One bad file does not stop the others.
- `jzr env compare` exits 1 when it finds a difference, 2 when a file cannot be read.
- Never put a secret on the command line: `jzr jwt` takes it with `--secret-env` or `--secret-file`.
- jzr does not edit spreadsheets. Use another tool for that.
- Do not guess options: an unknown one exits 2.
