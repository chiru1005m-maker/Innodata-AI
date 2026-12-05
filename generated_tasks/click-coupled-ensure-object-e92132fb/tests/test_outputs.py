import click
import pytest
from click.testing import CliRunner


class State:
    def __init__(self):
        self.count = 0


pass_state = click.make_pass_decorator(State, ensure=True)
pass_existing = click.make_pass_decorator(State)


def test_ensure_creates_and_shares_instance():
    @click.group()
    @pass_state
    def cli(state):
        state.count += 1

    @cli.command()
    @pass_state
    def sub(state):
        click.echo(f"{type(state).__name__}:{state.count}")

    r = CliRunner().invoke(cli, ["sub"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "State:1"


def test_ensure_reuses_provided_object():
    @click.command()
    @pass_state
    def cli(state):
        click.echo(state.count)

    s = State()
    s.count = 41
    r = CliRunner().invoke(cli, obj=s)
    assert r.exit_code == 0 and r.output.strip() == "41"


def test_without_ensure_existing_object_passes():
    @click.command()
    @pass_existing
    def cli(state):
        click.echo(type(state).__name__)

    r = CliRunner().invoke(cli, obj=State())
    assert r.exit_code == 0 and r.output.strip() == "State"


def test_without_ensure_missing_raises():
    @click.command()
    @pass_existing
    def cli(state):
        click.echo("unreachable")

    r = CliRunner().invoke(cli, [])
    assert isinstance(r.exception, RuntimeError)


def test_context_ensure_object_api():
    ctx = click.Context(click.Command("x"))
    obj = ctx.ensure_object(State)
    assert isinstance(obj, State)
    assert ctx.ensure_object(State) is obj
