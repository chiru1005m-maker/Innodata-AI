import click
import pytest
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.argument("pct", type=click.IntRange(0, 100, **kw))
    def cli(pct):
        click.echo(pct)
    return cli


@pytest.mark.parametrize("v", ["0", "50", "100"])
def test_inclusive_values(v):
    r = CliRunner().invoke(_cli(), [v])
    assert r.exit_code == 0 and r.output.strip() == v


def test_above_range_rejected():
    assert CliRunner().invoke(_cli(), ["101"]).exit_code == 2


def test_max_open_excludes_upper_bound():
    assert CliRunner().invoke(_cli(max_open=True), ["100"]).exit_code == 2
    assert CliRunner().invoke(_cli(max_open=True), ["99"]).exit_code == 0


def test_float_range_upper_bound():
    @click.command()
    @click.argument("x", type=click.FloatRange(0, 1))
    def cli(x):
        click.echo(x)
    r = CliRunner().invoke(cli, ["1"])
    assert r.exit_code == 0 and r.output.strip() == "1.0"
