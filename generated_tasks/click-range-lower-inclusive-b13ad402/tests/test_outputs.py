import click
import pytest
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.option("--n", type=click.IntRange(1, 10, **kw))
    def cli(n):
        click.echo(n)
    return cli


def test_lower_bound_inclusive():
    r = CliRunner().invoke(_cli(), ["--n", "1"])
    assert r.exit_code == 0 and r.output.strip() == "1"


def test_upper_bound_inclusive():
    r = CliRunner().invoke(_cli(), ["--n", "10"])
    assert r.exit_code == 0 and r.output.strip() == "10"


def test_min_open_excludes_lower_bound():
    r = CliRunner().invoke(_cli(min_open=True), ["--n", "1"])
    assert r.exit_code == 2
    r = CliRunner().invoke(_cli(min_open=True), ["--n", "2"])
    assert r.exit_code == 0


def test_range_repr_is_closed():
    assert repr(click.IntRange(1, 10)) == "<IntRange 1<=x<=10>"
