# Shared state objects are not created or reused by pass-object decorators

## Problem

A decorator built with `click.make_pass_decorator(State, ensure=True)` either raises a RuntimeError in commands where the object already exists, or hands `None` to commands where it should have been created on demand.

## Reproduction

```python
import click
from click.testing import CliRunner

class State:
    def __init__(self):
        self.count = 0

pass_state = click.make_pass_decorator(State, ensure=True)

@click.group()
@pass_state
def cli(state):
    state.count += 1

@cli.command()
@pass_state
def sub(state):
    click.echo(state.count)

print(CliRunner().invoke(cli, ["sub"]).output)   # expected: 1
```

## Expected behaviour

With `ensure=True` the first use creates a `State` on the context and later uses (including from subcommands) receive that same instance. Without `ensure`, an existing object is passed through, and a missing one raises the documented RuntimeError.

## Task

The `click` library is checked out at `/app` and installed in editable mode. Find and fix the underlying defect in the library source so the behaviour above is restored without breaking any other click functionality. Do not modify existing tests. Hidden tests exercise the symptom above plus nearby edge cases and click's own regression suite.
