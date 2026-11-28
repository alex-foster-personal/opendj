from __future__ import annotations

import ast
import bisect
import importlib.util
import io
import tokenize

from scripts.format_proof_model import CFG, Comment, Docstring, Side
from scripts.format_proof_regions import formatter_disabled


def _split_indent(line: str) -> tuple[str, str]:
    body = line.lstrip(CFG.RUFF_WHITESPACE)
    return line[: len(line) - len(body)], body


def _indent_columns(indent: str) -> int | None:
    """ruff's width of a docstring line's indent when it is tabs then spaces: 8 columns a tab and 1 a space. None
    otherwise: ruff strips a no-break space as indent but counts it as nothing, and measures ` \t ` as 10 columns."""
    spaces = indent.lstrip("\t")
    if spaces.strip(" "):
        return None
    return (len(indent) - len(spaces)) * CFG.TAB_COLUMNS + len(spaces)


def _ruff_reindent(rest: list[str], indent: str) -> list[str] | None:
    """A docstring's lines after its first, trailing whitespace already stripped, re-indented as ruff does: to the
    statement's `indent` plus each line's indent beyond the least-indented, a blank line emptied, and a blank last
    line holding the closing quotes at `indent`. None when an indent has no column count ruff agrees with."""
    split = [_split_indent(line) for line in rest]
    widths = [width for width in (_indent_columns(line_indent) for line_indent, _ in split) if width is not None]
    if len(widths) != len(split):
        return None
    common = min(width for width, (_, body) in zip(widths, split, strict=True) if body)
    pairs = zip(widths, split, strict=True)
    relaid = [indent + " " * (width - common) + body if body else "" for width, (_, body) in pairs]
    return [*relaid[:-1], relaid[-1] or indent]


def _ruff_docstring(text: str, indent: str) -> str | None:
    """What ruff 0.16.3 makes of a plain docstring whose statement is indented by `indent`, and nothing looser: every
    line loses its trailing whitespace, the first its leading whitespace too, and the rest are re-indented. A `"` just
    inside the opening quotes gets one space, a docstring blank after its first line collapses onto it, and a blank one
    keeps one space. Lines split only at newlines, since a tab between words, a form feed or a blank first line is
    text `__doc__` carries and ruff keeps. None where ruff's output is not modeled, so the docstring's text must stay
    as it was: an indent that is not tabs then spaces, a `"` or a backslash just inside the closing quotes, where ruff
    pads or keeps its quotes, and three double quotes inside, which keep single quotes. Its text, not its spelling:
    the AST holds a string's value, and a same-value respelling is no change to it, docstring or not."""
    lines = [line.rstrip(CFG.RUFF_WHITESPACE) for line in text.split("\n")]
    first = lines[0].lstrip(CFG.RUFF_WHITESPACE)
    if first.startswith('"'):
        first = " " + first  # ruff's pad, so the opening quotes do not run into the text
    if any(lines[1:]):
        rest = _ruff_reindent(lines[1:], indent)
        doc = None if rest is None else "\n".join([first, *rest])
    elif first or not text:
        doc = first
    else:
        doc = " "  # ruff keeps one space in a blank docstring, and none in an empty one
    if doc is None or doc.endswith(('"', "\\")) or '"""' in text:
        return None
    return doc


def _is_plain_literal(source: str, node: ast.Constant) -> bool:
    """True when the source between the literal's quotes IS its value: no escape, line continuation or second piece.
    Otherwise `__doc__` cannot tell an escaped tab, which ruff keeps, from a literal one, which it may strip."""
    text = ast.get_source_segment(source, node)
    if text is None:
        return False
    opening = len(text) - len(text.lstrip("rRuU"))
    quote = 3 if text[opening : opening + 3] in ('"""', "'''") else 1
    return text[opening + quote : len(text) - quote] == node.value


def _dump_without_docstrings(source: str, verbatim_rows: frozenset[int]) -> tuple[str, list[Docstring]]:
    """The AST dump with every docstring blanked, and the docstrings in walk order, so equal dumps pair them up."""
    tree = ast.parse(source)
    lines = source.split("\n")  # decode_source leaves only newlines, and the AST numbers lines by them
    found: list[Docstring] = []
    for node in ast.walk(tree):
        if not isinstance(node, CFG.DOCSTRING_OWNERS) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            prefix = lines[first.lineno - 1].encode()[: first.col_offset].decode()
            indent = None if prefix.strip(" \t") else prefix
            plain = _is_plain_literal(source, first.value)
            found.append(Docstring(first.value.value, indent, plain, first.lineno in verbatim_rows))
            first.value.value = ""
    return ast.dump(tree), found


def _docstrings_match(before: list[Docstring], after: list[Docstring]) -> bool:
    """Each head docstring is its base's text, or exactly ruff's re-layout of a plain base at the head's indent, and
    only its base's text where ruff formats nothing. One way, as ruff only strips and re-indents: a head that adds
    whitespace ruff would strip is a real edit. Where ruff formats is read from the base, which is what ruff read."""
    return len(before) == len(after) and all(
        new.text == old.text
        or (
            not old.verbatim
            and old.plain
            and new.indent is not None
            and new.text == _ruff_docstring(old.text, new.indent)
        )
        for old, new in zip(before, after, strict=True)
    )


def _node_bounds(tree: ast.Module) -> tuple[list[int], list[int]]:
    """The first line of every positioned node and the last line of every node that ends on its own token, each
    sorted. Equal ASTs have equal node sets, and a comment runs to the end of its line, so a node on a comment's
    row opens and closes before it."""
    nodes = list(ast.walk(tree))
    starts = sorted(node.lineno for node in nodes if isinstance(node, CFG.POSITIONED_NODES))
    ends = sorted(node.end_lineno or node.lineno for node in nodes if isinstance(node, CFG.OWN_END_NODES))
    return starts, ends


def _ruff_comment(text: str) -> str:
    """What ruff format makes of a comment: trailing whitespace goes (ruff's set, so a trailing U+001C stays), a
    leading no-break space becomes a space, and `#x` gains one space unless x is ! : # or ' (shebangs, Sphinx,
    banners). Inner spacing is kept, because `# no sec` and `# nosec` differ to the tools that read them."""
    body = text.rstrip(CFG.RUFF_WHITESPACE)[1:]
    if body.startswith("\u00a0"):
        body = " " + body[1:]
    if body and not body.startswith((" ", "!", ":", "#", "'")):
        body = " " + body
    return "#" + body


def _is_fixed_token(tok: tokenize.TokenInfo) -> bool:
    """A token ruff never adds or drops: a name, keyword, number or operator, but not a string, which it joins."""
    if tok.type == tokenize.OP:
        return tok.string not in CFG.MOVABLE_OPERATORS
    return tok.type in (tokenize.NAME, tokenize.NUMBER)


def _string_pieces_before_each_comment(tokens: list[tokenize.TokenInfo]) -> list[int]:
    """Per comment, in order: how many pieces of an implicitly concatenated string precede it when it sits between
    two of them, else 0. The pieces make one node, so its bounds cannot tell `"a"  # c` then `"b"` from `"a"` then
    `"b"  # c`, and ruff joins pieces only when no comment sits between them, so this index is fixed."""
    positions: list[int] = []
    waiting: list[int] = []  # comments after a piece, until the next token shows whether another piece follows
    run = depth = 0
    for tok in tokens:
        if tok.type == tokenize.COMMENT and depth:
            positions.append(0)  # inside an f-string's replacement field, which 3.12 allows: not between pieces
        elif tok.type == tokenize.COMMENT:
            waiting.append(len(positions))
            positions.append(run)
        elif depth:  # a field's names and operators are not pieces; _comments counts them as fixed tokens
            depth += (tok.type in CFG.PIECE_OPENERS) - (tok.type in CFG.PIECE_CLOSERS)
        elif tok.type in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT):
            continue
        elif tok.type == tokenize.STRING or tok.type in CFG.PIECE_OPENERS:
            depth = int(tok.type in CFG.PIECE_OPENERS)
            run += 1
            waiting.clear()
        else:
            for index in waiting:
                positions[index] = 0
            waiting.clear()
            run = 0
    return positions


def _comments_match(before: list[Comment], after: list[Comment]) -> bool:
    """Same places, and each head comment is its base comment untouched or exactly what ruff makes of it, and only
    untouched where ruff formats nothing. One-way, because ruff only strips and adds space: `# x` to `#x`, or a
    trailing space added, is no ruff output. Where ruff formats is read from the base, which is what ruff read."""
    return len(before) == len(after) and all(
        old.place == new.place and (new.text == old.text or (not old.verbatim and new.text == _ruff_comment(old.text)))
        for old, new in zip(before, after, strict=True)
    )


def _comments(source: str, tokens: list[tokenize.TokenInfo], verbatim_rows: frozenset[int]) -> list[Comment]:
    """Every comment in order, with its place and text: its line is layout, its words and place are not.

    Its place in the tree is how many AST nodes open and close before it, which counts statements, strings and `...`
    alike and survives ruff adding or dropping parentheses, commas and string pieces, and how many fixed tokens
    precede it: names, keywords, numbers and operators, which ruff never adds or drops, and which cover `else:` and
    `+`, since neither has a node. ruff does move a trailing operator past an end-of-line comment (`a +  # c` then
    `b` becomes `a  # c` then `+ b`), and that fails here, the safe side. ruff keeps an end-of-line comment at the end
    of a line, and coverage reads `if x:  # pragma: no cover` as the whole block but a comment-only line as nothing,
    so that is part of it too. One node can span several string pieces, so the piece a comment follows counts too.
    What is left uncounted is `( ) , ;`, which ruff adds and drops, and a comment moved across only those stays on
    the same line of the same code."""
    starts, ends = _node_bounds(ast.parse(source))
    pieces = iter(_string_pieces_before_each_comment(tokens))
    found: list[Comment] = []
    fixed_tokens = 0
    prev_row = 0  # A comment is own-line when the token before it ended on an earlier row: only code can end on its.
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            row = tok.start[0]
            place = (
                bisect.bisect_right(starts, row),
                bisect.bisect_right(ends, row),
                fixed_tokens,
                prev_row != row,
                next(pieces),
            )
            found.append(Comment(place, tok.string, row in verbatim_rows))
        elif _is_fixed_token(tok):
            fixed_tokens += 1
        prev_row = tok.end[0]
    return found


def _read_side(source: str) -> Side:
    """One side of a file: its AST without docstrings, its docstrings and its comments, each marked where ruff
    formats nothing. A docstring on a `# fmt: skip` pragma's own line is held by it; the pragma itself is not."""
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    rows, pragmas = formatter_disabled(tokens)
    dump, docstrings = _dump_without_docstrings(source, rows)
    return Side(dump, docstrings, _comments(source, tokens, rows - pragmas))


def _runs_a_shebang(data: bytes) -> bool:
    """The kernel reads a shebang only at byte 0, so its POSITION is semantics. Its words are a comment's."""
    return data.startswith(b"#!")
