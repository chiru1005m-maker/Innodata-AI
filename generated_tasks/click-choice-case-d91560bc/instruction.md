# Choice options match case-insensitively without being asked to

## Problem

An option using `click.Choice([...])` accepts input whose letter case differs from the declared choices, even though case-insensitive matching was never enabled.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.option("--colour", type=click.Choice(["Red", "Green"]))
def cli(colour):
    click.echo(colour)

r = CliRunner().invoke(cli, ["--colour", "red"])
print(r.exit_code, r.output)   # currently: 0 "Red"
```

## Expected behaviour

By default `click.Choice` is case sensitive: `red` must be rejected (exit status 2, message containing `is not one of`) when only `Red` is declared. Passing `case_sensitive=False` must still enable case-insensitive matching and return the originally declared spelling.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
