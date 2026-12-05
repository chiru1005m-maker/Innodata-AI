# A single dash can no longer be used as a positional value

## Problem

The conventional placeholder `-` (stdin/stdout) is rejected with an unknown-option error instead of being treated as an ordinary positional argument.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.argument("src", type=click.File("r"))
def cli(src):
    click.echo(src.read())

r = CliRunner().invoke(cli, ["-"], input="data")
print(r.exit_code, r.output)   # currently: "No such option: -"
```

## Expected behaviour

`-` is a plain positional value, so `cli -` must succeed and `click.File('r')` must resolve it to standard input. Real options like `-v` or `--flag` are unaffected.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
