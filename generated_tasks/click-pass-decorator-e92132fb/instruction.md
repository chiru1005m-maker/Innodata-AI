# Custom pass-object decorators refuse to hand over the context object

## Problem

A decorator produced by `click.make_pass_decorator(SomeType)` raises a `RuntimeError` complaining about a missing context object even though a matching object is stored on the context.

## Reproduction

```python
import click
from click.testing import CliRunner

class Config:
    verbose = True

pass_config = click.make_pass_decorator(Config)

@click.command()
@pass_config
def cli(config):
    click.echo(config.verbose)

r = CliRunner().invoke(cli, obj=Config())
print(r.exit_code, r.exception)   # currently: RuntimeError
```

## Expected behaviour

If an object of the requested type exists on the context chain it is passed as the first argument. Only when none exists (and `ensure=False`) does the decorator raise the RuntimeError.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
