import click
import pytest
from click.testing import CliRunner


@click.command()
@click.option("--name")
@click.option("--pt", nargs=2, type=int)
def cli(name, pt):
    click.echo(f"{name}:{pt}")


def test_single_value_last():
    r = CliRunner().invoke(cli, ["--name", "bob"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "bob:None"


def test_multi_value_last():
    r = CliRunner().invoke(cli, ["--pt", "3", "4"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "None:(3, 4)"


def test_missing_single_value_still_errors():
    r = CliRunner().invoke(cli, ["--name"])
    assert r.exit_code == 2
    assert "requires an argument" in r.output


def test_missing_multi_value_still_errors():
    r = CliRunner().invoke(cli, ["--pt", "3"])
    assert r.exit_code == 2
    assert "requires 2 arguments" in r.output


def test_attached_forms():
    r = CliRunner().invoke(cli, ["--name=bob"])
    assert r.exit_code == 0 and r.output.strip() == "bob:None"
