# The lower bound of a numeric range is rejected

## Problem

With `click.IntRange(1, 10)` the smallest legal value (`1`) is reported as out of range, although bounds are supposed to be inclusive unless declared otherwise.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.option("--n", type=click.IntRange(1, 10))
def cli(n):
    click.echo(n)

print(CliRunner().invoke(cli, ["--n", "1"]).output)   # currently: usage error
```

## Expected behaviour

Range bounds are inclusive by default: both the lower and the upper bound must be accepted, and `min_open=True` must still make the lower bound exclusive.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
