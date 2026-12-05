import click
import pytest
from click.testing import CliRunner


def test_tuple_option_members_converted():
    @click.command()
    @click.option("--pair", type=(int, str))
    def cli(pair):
        click.echo(repr(pair))

    r = CliRunner().invoke(cli, ["--pair", "3", "abc"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "(3, 'abc')"


def test_tuple_type_object():
    @click.command()
    @click.option("--p", type=click.Tuple([float, int]))
    def cli(p):
        click.echo(repr(p))

    r = CliRunner().invoke(cli, ["--p", "1.5", "2"])
    assert r.exit_code == 0 and r.output.strip() == "(1.5, 2)"


def test_tuple_conversion_error_for_bad_member():
    @click.command()
    @click.option("--pair", type=(int, str))
    def cli(pair):
        click.echo(repr(pair))

    r = CliRunner().invoke(cli, ["--pair", "x", "abc"])
    assert r.exit_code == 2
    assert "is not a valid integer" in r.output


def test_tuple_arithmetic_uses_numbers():
    @click.command()
    @click.argument("pt", type=(int, int))
    def cli(pt):
        click.echo(pt[0] + pt[1])

    r = CliRunner().invoke(cli, ["3", "4"])
    assert r.exit_code == 0 and r.output.strip() == "7"
