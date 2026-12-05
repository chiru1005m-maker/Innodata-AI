import click
import pytest
from click.testing import CliRunner


@click.command()
@click.argument("name")
def cli(name):
    click.echo(f"hi {name}")


def test_extra_positional_rejected():
    r = CliRunner().invoke(cli, ["bob", "alice"])
    assert r.exit_code == 2
    assert "unexpected extra argument" in r.output


def test_no_positional_declared_rejects_extras():
    @click.command()
    def noargs():
        click.echo("ran")

    r = CliRunner().invoke(noargs, ["surprise"])
    assert r.exit_code == 2
    assert "unexpected extra argument" in r.output


def test_exact_args_ok():
    r = CliRunner().invoke(cli, ["bob"])
    assert r.exit_code == 0 and r.output.strip() == "hi bob"


def test_opt_in_allow_extra_args():
    @click.command(context_settings={"allow_extra_args": True})
    @click.pass_context
    def lenient(ctx):
        click.echo(",".join(ctx.args))

    r = CliRunner().invoke(lenient, ["a", "b"])
    assert r.exit_code == 0 and r.output.strip() == "a,b"
