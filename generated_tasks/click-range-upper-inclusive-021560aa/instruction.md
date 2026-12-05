# The upper bound of a numeric range is rejected

## Problem

With `click.IntRange(0, 100)` the largest legal value (`100`) is reported as out of range.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.argument("pct", type=click.IntRange(0, 100))
def cli(pct):
    click.echo(pct)

print(CliRunner().invoke(cli, ["100"]).output)   # currently: usage error
```

## Expected behaviour

Bounds are inclusive unless `max_open=True` is passed; `100` must be accepted and `101` rejected.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
