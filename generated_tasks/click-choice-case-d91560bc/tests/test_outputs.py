import click
import pytest
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.option("--c", type=click.Choice(["Red", "Green"], **kw))
    def cli(c):
        click.echo(c)
    return cli


def test_default_is_case_sensitive():
    r = CliRunner().invoke(_cli(), ["--c", "red"])
    assert r.exit_code == 2
    assert "is not one of" in r.output


def test_exact_case_accepted():
    r = CliRunner().invoke(_cli(), ["--c", "Red"])
    assert r.exit_code == 0 and r.output.strip() == "Red"


def test_explicit_insensitive_returns_declared_spelling():
    r = CliRunner().invoke(_cli(case_sensitive=False), ["--c", "gREEN"])
    assert r.exit_code == 0 and r.output.strip() == "Green"


def test_attribute_default():
    assert click.Choice(["a"]).case_sensitive is True
