# An option's value is missing when it is the final token

## Problem

When an option that takes a value is the last thing on the command line (`cli --name bob`) click claims the option requires an argument, although the value is right there.

## Reproduction

```python
import click
from click.testing import CliRunner

@click.command()
@click.option("--name")
def cli(name):
    click.echo(name)

print(CliRunner().invoke(cli, ["--name", "bob"]).output)   # currently: usage error
```

## Expected behaviour

Exactly enough trailing tokens must be consumed as the option's value(s), for options taking one value and for multi-value options. Truly missing values still raise `requires an argument` / `requires 2 arguments` errors.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
