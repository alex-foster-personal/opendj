from __future__ import annotations

import ast
import re
import tokenize
from dataclasses import dataclass, field

# A comment's place: AST nodes opened and closed before it, fixed tokens before it, own-line, string piece.
Place = tuple[int, int, int, bool, int]


class CFG:
    IGNORE_REVS_FILE: str = ".git-blame-ignore-revs"
    FORMAT_SUBJECT_PREFIX: str = "style(format):"
    SHA_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{40}$")
    # A fixed-length tuple type, so mypy narrows isinstance() to nodes that have .body.
    # Nodes whose last token is their own. Every other node ends on its last child or on a redundant `)` that ruff
    # may drop, as `x = (\n    1  # c\n)` becomes `x = 1  # c`, so its end is not a place a comment can be held to.
    POSITIONED_NODES: tuple[
        type[ast.stmt],
        type[ast.expr],
        type[ast.excepthandler],
        type[ast.arg],
        type[ast.keyword],
        type[ast.alias],
        type[ast.pattern],
    ] = (ast.stmt, ast.expr, ast.excepthandler, ast.arg, ast.keyword, ast.alias, ast.pattern)
    OWN_END_NODES: tuple[type[ast.expr], ...] = (
        ast.Name,
        ast.Constant,
        ast.JoinedStr,
        ast.Attribute,
        ast.Call,
        ast.Subscript,
        ast.List,
        ast.Dict,
        ast.Set,
        ast.ListComp,
        ast.SetComp,
        ast.DictComp,
    )
    # A symlink's blob is its target and a gitlink's is a commit, so only these entries hold Python source.
    REGULAR_FILE_MODES: frozenset[str] = frozenset({"100644", "100755"})
    # An f-string or t-string is one string piece from its START token to its END token (Python 3.12 and later).
    PIECE_OPENERS: frozenset[int] = frozenset(
        number for number, name in tokenize.tok_name.items() if name in {"FSTRING_START", "TSTRING_START"}
    )
    PIECE_CLOSERS: frozenset[int] = frozenset(
        number for number, name in tokenize.tok_name.items() if name in {"FSTRING_END", "TSTRING_END"}
    )
    # The only operator tokens ruff adds or drops: parentheses, trailing commas, and the `;` it splits statements at.
    MOVABLE_OPERATORS: frozenset[str] = frozenset({"(", ")", ",", ";"})
    # ruff's whitespace, in docstrings and comments, is Unicode White_Space (Rust's char::is_whitespace): Python's
    # isspace() less U+001C to U+001F. Measured per character against ruff 0.16.3 in reviews 1l and 1m.
    RUFF_WHITESPACE: str = (
        "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
        "\u2028\u2029\u202f\u205f\u3000"
    )
    # A tab in a docstring's indent is this many columns to ruff, whatever its configured indent width.
    TAB_COLUMNS: int = 8
    DOCSTRING_OWNERS: tuple[type[ast.Module], type[ast.ClassDef], type[ast.FunctionDef], type[ast.AsyncFunctionDef]] = (
        ast.Module,
        ast.ClassDef,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
    )


@dataclass
class Result:
    exit_code: int
    files_checked: int = 0
    docstring_normalized: int = 0
    lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Docstring:
    text: str
    indent: str | None  # its statement's indent, None when code precedes it on its line
    plain: bool  # the source between its quotes IS its text
    verbatim: bool  # where ruff formats nothing, so only its own text matches


@dataclass(frozen=True)
class Comment:
    place: Place
    text: str
    verbatim: bool  # where ruff formats nothing, so only its own text matches


@dataclass(frozen=True)
class Side:
    """One side of a changed file, as `prove` compares it."""

    dump: str  # the AST with every docstring blanked
    docstrings: list[Docstring]
    comments: list[Comment]
