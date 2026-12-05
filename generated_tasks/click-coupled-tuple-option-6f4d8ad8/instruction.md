# Multi-value typed options misbehave when they end the command line

## Problem

A coordinate-style option declared with `type=(int, int)` produces nonsense: invoked as `cli --point 3 4` the command either rejects the option as lacking arguments or, in other layouts, concatenates `3` and `4` into `34` when adding them.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.option("--point", type=(int, int))
@click.option("--tag", default="")
def cli(point, tag):
    click.echo(point[0] + point[1])

print(CliRunner().invoke(cli, ["--tag", "t", "--point", "3", "4"]).output)
```

## Expected behaviour

`--point 3 4` must work wherever it appears (including as the last tokens) and the callback must receive integers so that `3 + 4 == 7`. Short or malformed input must still be reported as usage errors.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
