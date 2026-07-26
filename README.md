# claude-plugin-statusline

A statusline for [Claude Code](https://claude.com/claude-code) showing context
usage, session cost, rolling 30-day cost, and rate-limit consumption.

```
~/.claude · Opus 5 · xhigh
ctx 40.0k/1M 4% · $0.77 sess · $12.43 30d · 5h 16% · 7d 2%
```

| Field | Source |
|---|---|
| Folder, model, effort | statusLine payload |
| `ctx` — context tokens and % of window | statusLine payload |
| `sess` — session cost | statusLine payload |
| `30d` — rolling 30-day cost | computed from `~/.claude/projects/**/*.jsonl` |
| `5h` / `7d` — rate-limit consumption | statusLine payload |

Percentages are green below 50%, yellow to 79%, red at 80% and above.

## Requirements

Claude Code 2.1.220+, Python 3.9+. No third-party packages.

## Install

```sh
git clone git@github.com:devy294/claude-plugin-statusline.git
cd claude-plugin-statusline
./install.sh
```

The installer adds a `statusLine` entry to `~/.claude/settings.json` pointing at
this checkout, backing up the previous file to `settings.json.bak`. To do it by
hand instead:

```json
{
  "statusLine": {
    "type": "command",
    "command": "/opt/homebrew/bin/python3 /path/to/claude-plugin-statusline/statusline.py"
  }
}
```

Use an absolute interpreter path — the `PATH` Claude Code invokes the command
with is not guaranteed.

## Uninstall

```sh
mv ~/.claude/settings.json.bak ~/.claude/settings.json
rm -rf ~/.claude/statusline
```

## How it works

The statusline command runs on every render, so it must be fast. Everything
except the 30-day cost comes free in the payload Claude Code writes to stdin.

The 30-day figure is computed by `rollup.py`, which walks the transcript files,
dedupes by `requestId`, and prices each message against a built-in rate table
(including the 0.1× / 1.25× / 2× cache multipliers). Results are cached per file
by `(mtime, size)`, so only changed files are re-parsed.

`statusline.py` never runs that scan inline. It reads the cache and, if it is
older than 10 minutes, forks `rollup.py` detached and renders the previous value.
The 30-day number therefore lags by up to 10 minutes.

Runtime state lives in `~/.claude/statusline/`, never in this checkout.

## Note on cost figures

`sess` and `30d` are notional API-equivalent pricing. On a subscription plan they
are not amounts you are billed — treat them as a measure of how heavy the work
was. The `5h` and `7d` percentages are the figures that actually gate usage.

## Adding a model

A `?` after the 30-day figure (`$12.43? 30d`) means a model id was priced at the
Opus fallback rate because it is not in the table. Add it to `RATES` in
`pricing.py`, then `rm ~/.claude/statusline/cache.json` to force a recompute.

## Tests

```sh
python3 -m unittest discover -s tests -t . -v
```

## Not a plugin

Despite the name, Claude Code plugins cannot provide a statusline — the plugin
manifest supports `agents`, `commands`, `hooks`, `mcpServers`, and `skills` only.
A statusline is always a `settings.json` entry, which is what `install.sh` writes.

## License

See [LICENSE](LICENSE).
