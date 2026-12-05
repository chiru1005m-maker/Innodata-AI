import click
import pytest
from click.testing import CliRunner


def test_dash_is_positional():
    @click.command()
    @click.argument("path")
    def cli(path):
        click.echo(path)

    r = CliRunner().invoke(cli, ["-"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "-"


def test_dash_file_reads_stdin():
    @click.command()
    @click.argument("src", type=click.File("r"))
    def cli(src):
        click.echo(src.read().upper())

    r = CliRunner().invoke(cli, ["-"], input="hello")
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "HELLO"


def test_dash_mixed_with_options():
    @click.command()
    @click.option("-v", "--verbose", is_flag=True)
    @click.argument("src")
    def cli(verbose, src):
        click.echo(f"{verbose}:{src}")

    r = CliRunner().invoke(cli, ["-v", "-"])
    assert r.exit_code == 0 and r.output.strip() == "True:-"


def test_real_unknown_short_option_still_rejected():
    @click.command()
    @click.argument("src", required=False)
    def cli(src):
        click.echo(src)

    r = CliRunner().invoke(cli, ["-x"])
    assert r.exit_code == 2 and "No such option" in r.output
