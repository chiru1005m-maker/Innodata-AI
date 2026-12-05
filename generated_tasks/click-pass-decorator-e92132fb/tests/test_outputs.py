import click
import pytest
from click.testing import CliRunner


class Config:
    def __init__(self, name="cfg"):
        self.name = name


pass_config = click.make_pass_decorator(Config)


@click.command()
@pass_config
def cli(config):
    click.echo(config.name)


def test_object_is_passed():
    r = CliRunner().invoke(cli, obj=Config("alpha"))
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "alpha"


def test_object_found_via_parent_context():
    @click.group()
    @click.pass_context
    def grp(ctx):
        ctx.obj = Config("parent")

    @grp.command()
    @pass_config
    def sub(config):
        click.echo(config.name)

    r = CliRunner().invoke(grp, ["sub"])
    assert r.exit_code == 0 and r.output.strip() == "parent"


def test_missing_object_raises_runtime_error():
    r = CliRunner().invoke(cli, [])
    assert isinstance(r.exception, RuntimeError)
    assert "Managed to invoke callback without a context object" in str(r.exception)
