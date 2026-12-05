# Composite (tuple) parameter types are not converted

## Problem

An option declared with `type=(int, str)` hands the callback the raw command-line strings; the integer member stays a string (`'3'` instead of `3`).

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.option("--pair", type=(int, str))
def cli(pair):
    click.echo(repr(pair))

print(CliRunner().invoke(cli, ["--pair", "3", "abc"]).output)   # currently: ('3', 'abc')
```

## Expected behaviour

Each member of a tuple-typed parameter must be converted by its own type, so `--pair 3 abc` yields `(3, 'abc')`. A wrong number of values must still be reported.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
