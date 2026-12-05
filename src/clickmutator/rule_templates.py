"""Deterministic rule-based task catalog (the offline fallback for the synthesizer).

Each ``SiteRule`` pairs one *mutation site* (``Candidate.site_id``) with a
symptom-only bug report, a reproduction script and a pytest module.  Nothing in
here names the file, function or line that contains the bug (anti-leakage).
Coupled (hard) tasks combine two sites living in different modules and use a
single scenario that only passes when *both* are repaired.
"""

from __future__ import annotations

from dataclasses import dataclass, field

TEST_HEADER = '''\
import click
import pytest
from click.testing import CliRunner

'''


@dataclass(frozen=True)
class SiteRule:
    key: str  # catalog key (single site id, or "coupled:<name>")
    sites: tuple[str, ...]  # site_ids that must all be mutated
    difficulty: str
    title: str
    symptom: str
    expected: str
    repro: str
    tests: str
    tags: tuple[str, ...] = ()
    regression: tuple[str, ...] = ()  # upstream click test files (validated at gen time)


RULES: list[SiteRule] = [
    # ------------------------------------------------------------------ EASY
    SiteRule(
        key="range-check",
        sites=("exception_guard:types:_NumberRangeBase.convert:0",),
        difficulty="easy",
        title="Numeric range constraints are not enforced",
        symptom=(
            "Options and arguments declared with `click.IntRange` / `click.FloatRange` "
            "accept values that lie outside the declared bounds. The command runs "
            "normally instead of reporting a usage error."
        ),
        expected=(
            "A value outside the range must make the command exit with status 2 and print "
            "an error containing `is not in the range`. Values inside the range keep working."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--level", type=click.IntRange(1, 10))
def cli(level):
    click.echo(f"level={level}")

r = CliRunner().invoke(cli, ["--level", "99"])
print(r.exit_code, r.output)   # currently: 0 "level=99"
''',
        tests=TEST_HEADER + '''\

def _make(rng):
    @click.command()
    @click.option("--n", type=rng)
    def cli(n):
        click.echo(f"n={n}")
    return cli


@pytest.mark.parametrize("value", ["0", "11", "-5", "100"])
def test_int_range_rejects_out_of_range(value):
    r = CliRunner().invoke(_make(click.IntRange(1, 10)), ["--n", value])
    assert r.exit_code == 2, r.output
    assert "is not in the range" in r.output


@pytest.mark.parametrize("value", ["1", "5", "10"])
def test_int_range_accepts_in_range(value):
    r = CliRunner().invoke(_make(click.IntRange(1, 10)), ["--n", value])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == f"n={value}"


@pytest.mark.parametrize("value", ["-0.1", "1.5"])
def test_float_range_rejects_out_of_range(value):
    r = CliRunner().invoke(_make(click.FloatRange(0.0, 1.0)), ["--n", value])
    assert r.exit_code == 2, r.output
    assert "is not in the range" in r.output


def test_open_one_sided_range():
    cli = _make(click.IntRange(min=0))
    assert CliRunner().invoke(cli, ["--n", "-1"]).exit_code == 2
    assert CliRunner().invoke(cli, ["--n", "0"]).exit_code == 0


def test_clamp_still_clamps():
    r = CliRunner().invoke(_make(click.IntRange(1, 10, clamp=True)), ["--n", "99"])
    assert r.exit_code == 0 and r.output.strip() == "n=10"
''',
        tags=("types", "validation"),
        regression=("tests/test_types.py",),
    ),
    SiteRule(
        key="choice-case",
        sites=("flag_flip:types:Choice.__init__:0",),
        difficulty="easy",
        title="Choice options match case-insensitively without being asked to",
        symptom=(
            "An option using `click.Choice([...])` accepts input whose letter case differs "
            "from the declared choices, even though case-insensitive matching was never enabled."
        ),
        expected=(
            "By default `click.Choice` is case sensitive: `red` must be rejected (exit status 2, "
            "message containing `is not one of`) when only `Red` is declared. "
            "Passing `case_sensitive=False` must still enable case-insensitive matching and "
            "return the originally declared spelling."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--colour", type=click.Choice(["Red", "Green"]))
def cli(colour):
    click.echo(colour)

r = CliRunner().invoke(cli, ["--colour", "red"])
print(r.exit_code, r.output)   # currently: 0 "Red"
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("types", "defaults"),
        regression=("tests/test_types.py",),
    ),
    SiteRule(
        key="range-lower-inclusive",
        sites=("flag_flip:types:_NumberRangeBase.__init__:0",),
        difficulty="easy",
        title="The lower bound of a numeric range is rejected",
        symptom=(
            "With `click.IntRange(1, 10)` the smallest legal value (`1`) is reported as out of range, "
            "although bounds are supposed to be inclusive unless declared otherwise."
        ),
        expected=(
            "Range bounds are inclusive by default: both the lower and the upper bound must be accepted, "
            "and `min_open=True` must still make the lower bound exclusive."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--n", type=click.IntRange(1, 10))
def cli(n):
    click.echo(n)

print(CliRunner().invoke(cli, ["--n", "1"]).output)   # currently: usage error
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("types", "boundary"),
        regression=("tests/test_types.py",),
    ),
    SiteRule(
        key="range-upper-inclusive",
        sites=("flag_flip:types:_NumberRangeBase.__init__:1",),
        difficulty="easy",
        title="The upper bound of a numeric range is rejected",
        symptom=(
            "With `click.IntRange(0, 100)` the largest legal value (`100`) is reported as out of range."
        ),
        expected=(
            "Bounds are inclusive unless `max_open=True` is passed; `100` must be accepted and `101` rejected."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.argument("pct", type=click.IntRange(0, 100))
def cli(pct):
    click.echo(pct)

print(CliRunner().invoke(cli, ["100"]).output)   # currently: usage error
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("types", "boundary"),
        regression=("tests/test_types.py",),
    ),
    SiteRule(
        key="bool-guard",
        sites=("exception_guard:types:BoolParamType.convert:0",),
        difficulty="easy",
        title="Invalid boolean values are silently accepted",
        symptom=(
            "An option typed as `bool` (or `click.BOOL`) accepts arbitrary text such as `maybe` and the callback "
            "receives a meaningless value instead of the command failing with a usage error."
        ),
        expected=(
            "Unrecognised boolean text must produce exit status 2 with a message containing "
            "`is not a valid boolean`. Recognised spellings (`yes`, `no`, `1`, `0`, `true`, `false`, "
            "`on`, `off`, ...) keep working."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--flag", type=bool)
def cli(flag):
    click.echo(repr(flag))

print(CliRunner().invoke(cli, ["--flag", "maybe"]).output)   # currently: None
''',
        tests=TEST_HEADER + '''\

@click.command()
@click.option("--flag", type=bool)
def cli(flag):
    click.echo(repr(flag))


@pytest.mark.parametrize("v", ["maybe", "2", "tru", "nope", "enabled"])
def test_invalid_rejected(v):
    r = CliRunner().invoke(cli, ["--flag", v])
    assert r.exit_code == 2
    assert "is not a valid boolean" in r.output


@pytest.mark.parametrize("v", ["yes", "TRUE", "on", "1", "t", "y"])
def test_truthy(v):
    r = CliRunner().invoke(cli, ["--flag", v])
    assert r.exit_code == 0 and r.output.strip() == "True"


@pytest.mark.parametrize("v", ["no", "False", "off", "0", "f", "n"])
def test_falsy(v):
    r = CliRunner().invoke(cli, ["--flag", v])
    assert r.exit_code == 0 and r.output.strip() == "False"
''',
        tags=("types", "validation"),
        regression=("tests/test_types.py",),
    ),
    SiteRule(
        key="unknown-option",
        sites=("flag_flip:core:Command:2",),
        difficulty="easy",
        title="Unknown options are swallowed instead of rejected",
        symptom=(
            "Passing an option that the command does not define (for example `--bogus`) no longer aborts the "
            "invocation. The unknown flag is quietly passed along as an extra argument."
        ),
        expected=(
            "By default an unknown option must produce exit status 2 and an error containing `No such option`. "
            "Commands that opt in with `context_settings={'ignore_unknown_options': True}` must still be "
            "allowed to receive such tokens."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.argument("rest", nargs=-1)
def cli(rest):
    click.echo(rest)

print(CliRunner().invoke(cli, ["--bogus"]).exit_code)   # currently: 0
''',
        tests=TEST_HEADER + '''\

@click.command()
@click.option("--known", is_flag=True)
@click.argument("rest", nargs=-1)
def cli(known, rest):
    click.echo(f"{known}:{rest}")


def test_unknown_option_rejected():
    r = CliRunner().invoke(cli, ["--bogus"])
    assert r.exit_code == 2
    assert "No such option" in r.output


def test_unknown_short_option_rejected():
    r = CliRunner().invoke(cli, ["-z"])
    assert r.exit_code == 2
    assert "No such option" in r.output


def test_known_option_works():
    r = CliRunner().invoke(cli, ["--known", "a", "b"])
    assert r.exit_code == 0 and r.output.strip() == "True:('a', 'b')"


def test_opt_in_ignore_unknown_options():
    @click.command(context_settings={"ignore_unknown_options": True})
    @click.argument("rest", nargs=-1)
    def lenient(rest):
        click.echo(rest)

    r = CliRunner().invoke(lenient, ["--bogus", "x"])
    assert r.exit_code == 0 and r.output.strip() == "('--bogus', 'x')"


def test_command_attribute_default():
    assert click.Command("x").ignore_unknown_options is False
''',
        tags=("core", "parsing"),
        regression=("tests/test_parser.py", "tests/test_options.py"),
    ),
    SiteRule(
        key="extra-args",
        sites=("flag_flip:core:Command:0",),
        difficulty="easy",
        title="Surplus positional arguments are no longer reported",
        symptom=(
            "A command that declares no (or fewer) positional arguments than were supplied does not complain "
            "about the surplus; it runs as if nothing was wrong."
        ),
        expected=(
            "Surplus positional arguments must yield exit status 2 and a message containing "
            "`unexpected extra argument`. Commands created with `context_settings={'allow_extra_args': True}` "
            "keep accepting extras."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
def cli():
    click.echo("ran")

r = CliRunner().invoke(cli, ["surprise"])
print(r.exit_code, r.output)   # currently: 0 "ran"
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("core", "parsing"),
        regression=("tests/test_commands.py", "tests/test_arguments.py"),
    ),
    SiteRule(
        key="required-option",
        sites=("exception_guard:core:Parameter.process_value:0",),
        difficulty="easy",
        title="Required options may be omitted",
        symptom=(
            "An option or argument declared `required=True` can be left out; the command runs and the callback "
            "receives an empty / `None` value instead of the invocation being rejected."
        ),
        expected=(
            "A missing required option must exit with status 2 and print `Missing option '--name'`; "
            "a missing required argument must print `Missing argument 'FILE'`."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--name", required=True)
def cli(name):
    click.echo(f"name={name}")

print(CliRunner().invoke(cli, []).output)   # currently: name=None
''',
        tests=TEST_HEADER + '''\

@click.command()
@click.option("--name", required=True)
def opt_cli(name):
    click.echo(f"name={name}")


@click.command()
@click.argument("file")
def arg_cli(file):
    click.echo(file)


def test_missing_required_option():
    r = CliRunner().invoke(opt_cli, [])
    assert r.exit_code == 2
    assert "Missing option '--name'" in r.output


def test_missing_required_argument():
    r = CliRunner().invoke(arg_cli, [])
    assert r.exit_code == 2
    assert "Missing argument 'FILE'" in r.output


def test_required_option_supplied():
    r = CliRunner().invoke(opt_cli, ["--name", "bob"])
    assert r.exit_code == 0 and r.output.strip() == "name=bob"


def test_required_via_envvar():
    @click.command()
    @click.option("--name", required=True, envvar="TASK_NAME")
    def cli(name):
        click.echo(name)

    r = CliRunner().invoke(cli, [], env={"TASK_NAME": "zed"})
    assert r.exit_code == 0 and r.output.strip() == "zed"
''',
        tags=("core", "validation"),
        regression=("tests/test_options.py", "tests/test_arguments.py"),
    ),
    SiteRule(
        key="expose-value",
        sites=("flag_flip:core:Parameter.__init__:2",),
        difficulty="easy",
        title="Parameter values are not delivered to the command callback",
        symptom=(
            "Options and arguments are parsed and validated, but the command function is then called without "
            "them, which blows up with a `TypeError` about missing keyword arguments."
        ),
        expected=(
            "By default every parameter value is passed to the callback by name; "
            "`expose_value=False` remains the way to opt out."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--name", default="world")
def cli(name):
    click.echo(f"hello {name}")

r = CliRunner().invoke(cli, ["--name", "bob"])
print(r.exit_code, r.exception)   # currently: TypeError
''',
        tests=TEST_HEADER + '''\

def test_option_value_passed():
    @click.command()
    @click.option("--name", default="world")
    def cli(name):
        click.echo(f"hello {name}")

    r = CliRunner().invoke(cli, ["--name", "bob"])
    assert r.exception is None, r.exception
    assert r.output.strip() == "hello bob"


def test_argument_value_passed():
    @click.command()
    @click.argument("n", type=int)
    def cli(n):
        click.echo(n + 1)

    r = CliRunner().invoke(cli, ["41"])
    assert r.exit_code == 0 and r.output.strip() == "42"


def test_expose_value_false_hides_param():
    seen = {}

    def cb(ctx, param, value):
        seen["v"] = value
        return value

    @click.command()
    @click.option("--secret", expose_value=False, callback=cb)
    def cli():
        click.echo("ok")

    r = CliRunner().invoke(cli, ["--secret", "s3"])
    assert r.exit_code == 0 and r.output.strip() == "ok"
    assert seen["v"] == "s3"
''',
        tags=("core", "defaults"),
        regression=("tests/test_options.py", "tests/test_basic.py"),
    ),
    # ---------------------------------------------------------------- MEDIUM
    SiteRule(
        key="lone-dash-argument",
        sites=("boundary_inversion:parser:_OptionParser._process_args_for_options:0",),
        difficulty="medium",
        title="A single dash can no longer be used as a positional value",
        symptom=(
            "The conventional placeholder `-` (stdin/stdout) is rejected with an unknown-option error instead of "
            "being treated as an ordinary positional argument."
        ),
        expected=(
            "`-` is a plain positional value, so `cli -` must succeed and `click.File('r')` must "
            "resolve it to standard input. Real options like `-v` or `--flag` are unaffected."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.argument("src", type=click.File("r"))
def cli(src):
    click.echo(src.read())

r = CliRunner().invoke(cli, ["-"], input="data")
print(r.exit_code, r.output)   # currently: "No such option: -"
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("parser", "stdin"),
        regression=("tests/test_parser.py", "tests/test_arguments.py"),
    ),
    SiteRule(
        key="last-option-value",
        sites=("boundary_inversion:parser:_OptionParser._get_value_from_state:0",),
        difficulty="medium",
        title="An option's value is missing when it is the final token",
        symptom=(
            "When an option that takes a value is the last thing on the command line "
            "(`cli --name bob`) click claims the option requires an argument, "
            "although the value is right there."
        ),
        expected=(
            "Exactly enough trailing tokens must be consumed as the option's value(s), for options taking one value "
            "and for multi-value options. Truly missing values still raise `requires an argument` / "
            "`requires 2 arguments` errors."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--name")
def cli(name):
    click.echo(name)

print(CliRunner().invoke(cli, ["--name", "bob"]).output)   # currently: usage error
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("parser", "options"),
        regression=("tests/test_options.py", "tests/test_parser.py"),
    ),
    SiteRule(
        key="tuple-conversion",
        sites=("state_omission:types:Tuple.convert:0",),
        difficulty="medium",
        title="Composite (tuple) parameter types are not converted",
        symptom=(
            "An option declared with `type=(int, str)` hands the callback the raw command-line strings; "
            "the integer member stays a string (`'3'` instead of `3`)."
        ),
        expected=(
            "Each member of a tuple-typed parameter must be converted by its own type, "
            "so `--pair 3 abc` yields `(3, 'abc')`. A wrong number of values must still be reported."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--pair", type=(int, str))
def cli(pair):
    click.echo(repr(pair))

print(CliRunner().invoke(cli, ["--pair", "3", "abc"]).output)   # currently: ('3', 'abc')
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("types", "nargs"),
        regression=("tests/test_types.py", "tests/test_options.py"),
    ),
    SiteRule(
        key="explicit-envvar",
        sites=("default_short_circuit:core:Option.resolve_envvar_value:0",),
        difficulty="medium",
        title="Environment variables named on an option are ignored",
        symptom=(
            "An option declared with `envvar=\"APP_NAME\"` no longer picks its value up from the environment; "
            "the option behaves as if the variable were unset and falls back to its default."
        ),
        expected=(
            "When the environment variable named by `envvar` is set it supplies the option value, "
            "(command-line values still win over it). `auto_envvar_prefix` must keep working."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--name", envvar="APP_NAME", default="nobody")
def cli(name):
    click.echo(name)

print(CliRunner().invoke(cli, [], env={"APP_NAME": "bob"}).output)   # currently: nobody
''',
        tests=TEST_HEADER + '''\

@click.command()
@click.option("--name", envvar="APP_NAME", default="nobody")
def cli(name):
    click.echo(name)


def test_envvar_supplies_value():
    r = CliRunner().invoke(cli, [], env={"APP_NAME": "bob"})
    assert r.exit_code == 0 and r.output.strip() == "bob"


def test_cli_beats_envvar():
    r = CliRunner().invoke(cli, ["--name", "cli"], env={"APP_NAME": "bob"})
    assert r.exit_code == 0 and r.output.strip() == "cli"


def test_default_without_envvar():
    r = CliRunner().invoke(cli, [], env={})
    assert r.exit_code == 0 and r.output.strip() == "nobody"


def test_envvar_list_first_set_wins():
    @click.command()
    @click.option("--name", envvar=["FIRST_X", "SECOND_X"], default="d")
    def multi(name):
        click.echo(name)

    r = CliRunner().invoke(multi, [], env={"SECOND_X": "two"})
    assert r.exit_code == 0 and r.output.strip() == "two"


def test_auto_envvar_prefix():
    @click.command()
    @click.option("--colour", default="none")
    def auto(colour):
        click.echo(colour)

    r = CliRunner().invoke(auto, [], auto_envvar_prefix="MYAPP", env={"MYAPP_COLOUR": "teal"})
    assert r.exit_code == 0 and r.output.strip() == "teal"
''',
        tags=("core", "envvar"),
        regression=("tests/test_options.py",),
    ),
    SiteRule(
        key="pass-decorator",
        sites=("default_short_circuit:decorators:make_pass_decorator.decorator.new_func:0",),
        difficulty="medium",
        title="Custom pass-object decorators refuse to hand over the context object",
        symptom=(
            "A decorator produced by `click.make_pass_decorator(SomeType)` raises a `RuntimeError` complaining "
            "about a missing context object even though a matching object is stored on the context."
        ),
        expected=(
            "If an object of the requested type exists on the context chain it is passed as the first argument. "
            "Only when none exists (and `ensure=False`) does the decorator raise the RuntimeError."
        ),
        repro='''\
import click
from click.testing import CliRunner

class Config:
    verbose = True

pass_config = click.make_pass_decorator(Config)

@click.command()
@pass_config
def cli(config):
    click.echo(config.verbose)

r = CliRunner().invoke(cli, obj=Config())
print(r.exit_code, r.exception)   # currently: RuntimeError
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("decorators", "context"),
        regression=("tests/test_context.py", "tests/test_basic.py"),
    ),
    SiteRule(
        key="option-order",
        sites=("state_omission:parser:_Option.process:0",),
        difficulty="medium",
        title="Option callbacks run in declaration order instead of command-line order",
        symptom=(
            "Non-eager option callbacks are supposed to run in the order the options were typed on the command "
            "line. They now always run in the order the options were declared, so "
            "`cli --b 1 --a 2` triggers `a` before `b`."
        ),
        expected=(
            "Callbacks fire in the order the options appear on the command line (eager options first). "
            "Options not given on the command line are processed afterwards in declaration order."
        ),
        repro='''\
import click
from click.testing import CliRunner

seen = []
def cb(ctx, param, value):
    seen.append(param.name)
    return value

@click.command()
@click.option("--a", callback=cb)
@click.option("--b", callback=cb)
def cli(a, b):
    pass

CliRunner().invoke(cli, ["--b", "1", "--a", "2"])
print(seen)   # currently: ['a', 'b'] ; expected ['b', 'a']
''',
        tests=TEST_HEADER + '''\

def _build(seen):
    def cb(ctx, param, value):
        seen.append(param.name)
        return value

    @click.command()
    @click.option("--a", callback=cb)
    @click.option("--b", callback=cb)
    @click.option("--c", callback=cb)
    def cli(a, b, c):
        pass

    return cli


def test_command_line_order_is_respected():
    seen = []
    r = CliRunner().invoke(_build(seen), ["--c", "1", "--a", "2", "--b", "3"])
    assert r.exit_code == 0, r.output
    assert seen == ["c", "a", "b"]


def test_unspecified_options_follow_in_declaration_order():
    seen = []
    r = CliRunner().invoke(_build(seen), ["--c", "1"])
    assert r.exit_code == 0
    assert seen[0] == "c"
    assert sorted(seen[1:]) == ["a", "b"]


def test_eager_still_first():
    seen = []

    def cb(ctx, param, value):
        seen.append(param.name)
        return value

    @click.command()
    @click.option("--late", callback=cb)
    @click.option("--early", callback=cb, is_eager=True)
    def cli(late, early):
        pass

    r = CliRunner().invoke(cli, ["--late", "1", "--early", "2"])
    assert r.exit_code == 0
    assert seen == ["early", "late"]
''',
        tags=("parser", "callbacks"),
        regression=("tests/test_options.py", "tests/test_parser.py"),
    ),
    SiteRule(
        key="interspersed-positionals",
        sites=("state_omission:parser:_OptionParser._process_args_for_options:0",),
        difficulty="medium",
        title="Positional arguments before an option vanish",
        symptom=(
            "When positional arguments are mixed with options (`cli a --flag b`) the positional values are lost; "
            "the command sees no arguments or complains about missing ones."
        ),
        expected=(
            "Positionals and options may be freely interleaved: all positional tokens are collected in the order "
            "typed, independent of where options appear."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--flag", is_flag=True)
@click.argument("names", nargs=-1)
def cli(flag, names):
    click.echo(f"{flag}:{names}")

print(CliRunner().invoke(cli, ["a", "--flag", "b"]).output)   # currently: wrong / empty
''',
        tests=TEST_HEADER + '''\

@click.command()
@click.option("--flag", is_flag=True)
@click.argument("names", nargs=-1)
def cli(flag, names):
    click.echo(f"{flag}:{names}")


def test_interleaved():
    r = CliRunner().invoke(cli, ["a", "--flag", "b"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "True:('a', 'b')"


def test_positionals_only():
    r = CliRunner().invoke(cli, ["a", "b", "c"])
    assert r.exit_code == 0 and r.output.strip() == "False:('a', 'b', 'c')"


def test_options_first():
    r = CliRunner().invoke(cli, ["--flag", "a", "b"])
    assert r.exit_code == 0 and r.output.strip() == "True:('a', 'b')"


def test_double_dash_terminator():
    r = CliRunner().invoke(cli, ["a", "--", "--flag"])
    assert r.exit_code == 0 and r.output.strip() == "False:('a', '--flag')"


def test_required_single_after_option():
    @click.command()
    @click.option("-n", type=int, default=0)
    @click.argument("word")
    def one(n, word):
        click.echo(f"{n}:{word}")

    r = CliRunner().invoke(one, ["hello", "-n", "3"])
    assert r.exit_code == 0 and r.output.strip() == "3:hello"
''',
        tags=("parser", "arguments"),
        regression=("tests/test_arguments.py", "tests/test_parser.py"),
    ),
    SiteRule(
        key="group-interspersed",
        sites=("flag_flip:core:Group:1",),
        difficulty="medium",
        title="A group steals options that belong to its subcommand",
        symptom=(
            "In a command group, options placed after the subcommand name (`cli sub --name x`) are parsed by the "
            "group itself and rejected with `No such option`, although they belong to `sub`."
        ),
        expected=(
            "Everything after the subcommand name is parsed by the subcommand. Group-level options are only "
            "recognised before it."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.group()
def cli():
    pass

@cli.command()
@click.option("--name")
def sub(name):
    click.echo(name)

print(CliRunner().invoke(cli, ["sub", "--name", "x"]).output)   # currently: No such option
''',
        tests=TEST_HEADER + '''\

@click.group()
@click.option("--verbose", is_flag=True)
def cli(verbose):
    click.echo(f"verbose={verbose}")


@cli.command()
@click.option("--name")
@click.option("--verbose", "sub_verbose", is_flag=True)
def sub(name, sub_verbose):
    click.echo(f"name={name} sub_verbose={sub_verbose}")


def test_subcommand_option_after_name():
    r = CliRunner().invoke(cli, ["sub", "--name", "x"])
    assert r.exit_code == 0, r.output
    assert "name=x" in r.output


def test_group_option_before_name():
    r = CliRunner().invoke(cli, ["--verbose", "sub"])
    assert r.exit_code == 0
    assert "verbose=True" in r.output


def test_same_name_after_subcommand_belongs_to_sub():
    r = CliRunner().invoke(cli, ["sub", "--verbose"])
    assert r.exit_code == 0, r.output
    assert "verbose=False" in r.output
    assert "sub_verbose=True" in r.output


def test_group_attribute_default():
    assert click.Group("g").allow_interspersed_args is False
''',
        tags=("core", "groups"),
        regression=("tests/test_commands.py", "tests/test_chain.py"),
    ),
    # ------------------------------------------------------------------ HARD
    SiteRule(
        key="coupled:tuple-option",
        sites=(
            "boundary_inversion:parser:_OptionParser._get_value_from_state:0",
            "state_omission:types:Tuple.convert:0",
        ),
        difficulty="hard",
        title="Multi-value typed options misbehave when they end the command line",
        symptom=(
            "A coordinate-style option declared with `type=(int, int)` produces nonsense: invoked as "
            "`cli --point 3 4` the command either rejects the option as lacking arguments or, in other "
            "layouts, concatenates `3` and `4` into `34` when adding them."
        ),
        expected=(
            "`--point 3 4` must work wherever it appears (including as the last tokens) and the callback must "
            "receive integers so that `3 + 4 == 7`. Short or malformed input must still be reported as usage errors."
        ),
        repro='''\
import click
from click.testing import CliRunner

@click.command()
@click.option("--point", type=(int, int))
@click.option("--tag", default="")
def cli(point, tag):
    click.echo(point[0] + point[1])

print(CliRunner().invoke(cli, ["--tag", "t", "--point", "3", "4"]).output)
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("parser", "types", "coupled"),
        regression=("tests/test_options.py", "tests/test_types.py"),
    ),
    SiteRule(
        key="coupled:ensure-object",
        sites=(
            "default_short_circuit:decorators:make_pass_decorator.decorator.new_func:0",
            "default_short_circuit:core:Context.ensure_object:0",
        ),
        difficulty="hard",
        title="Shared state objects are not created or reused by pass-object decorators",
        symptom=(
            "A decorator built with `click.make_pass_decorator(State, ensure=True)` either raises a RuntimeError "
            "in commands where the object already exists, or hands `None` to commands where it should have "
            "been created on demand."
        ),
        expected=(
            "With `ensure=True` the first use creates a `State` on the context and later uses (including from "
            "subcommands) receive that same instance. Without `ensure`, an existing object is passed through, and a "
            "missing one raises the documented RuntimeError."
        ),
        repro='''\
import click
from click.testing import CliRunner

class State:
    def __init__(self):
        self.count = 0

pass_state = click.make_pass_decorator(State, ensure=True)

@click.group()
@pass_state
def cli(state):
    state.count += 1

@cli.command()
@pass_state
def sub(state):
    click.echo(state.count)

print(CliRunner().invoke(cli, ["sub"]).output)   # expected: 1
''',
        tests=TEST_HEADER + '''\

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
''',
        tags=("decorators", "core", "coupled"),
        regression=("tests/test_context.py", "tests/test_basic.py"),
    ),
]

RULES_BY_KEY = {r.key: r for r in RULES}
RULES_BY_SITE = {r.sites[0]: r for r in RULES if len(r.sites) == 1}
