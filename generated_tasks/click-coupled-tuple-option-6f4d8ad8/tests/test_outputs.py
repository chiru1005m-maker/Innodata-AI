import click
import pytest
from click.testing import CliRunner


@click.command()
@click.option("--point", type=(int, int))
@click.option("--tag", default="")
def cli(point, tag):
    click.echo(f"{point[0] + point[1]}:{tag}")


def test_point_last_on_line_is_summed():
    r = CliRunner().invoke(cli, ["--tag", "t", "--point", "3", "4"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "7:t"


def test_point_first_on_line_is_summed():
    r = CliRunner().invoke(cli, ["--point", "10", "20", "--tag", "x"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "30:x"


def test_too_few_values_reported():
    r = CliRunner().invoke(cli, ["--point", "3"])
    assert r.exit_code == 2
    assert "requires 2 arguments" in r.output


def test_non_integer_member_reported():
    r = CliRunner().invoke(cli, ["--point", "3", "x"])
    assert r.exit_code == 2
    assert "is not a valid integer" in r.output


def test_tuple_type_direct_call():
    t = click.Tuple([int, float])
    assert t.convert(("1", "2.5"), None, None) == (1, 2.5)
