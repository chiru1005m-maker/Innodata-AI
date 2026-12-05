# Surplus positional arguments are no longer reported

## Problem

A command that declares no (or fewer) positional arguments than were supplied does not complain about the surplus; it runs as if nothing was wrong.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
def cli():
    click.echo("ran")

r = CliRunner().invoke(cli, ["surprise"])
print(r.exit_code, r.output)   # currently: 0 "ran"
```

## Expected behaviour

Surplus positional arguments must yield exit status 2 and a message containing `unexpected extra argument`. Commands created with `context_settings={'allow_extra_args': True}` keep accepting extras.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
