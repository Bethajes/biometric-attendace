"""Writing stored text into files that other programs open."""

import re

from django.utils.html import format_html, format_html_join

# A spreadsheet reads a cell that starts with one of these as a formula.
FORMULA_SIGNS = ('=', '+', '-', '@', '\t', '\r', '\n')
# "-5", "+251 911 234 567": a number, not a formula.
NUMBER = re.compile(r'[+-][\d .,]+')


def spreadsheet_cell(value):
    """The value for a CSV or Excel cell. Text that would run as a formula gets
    an apostrophe in front, so that it stays text."""
    text = str(value)
    if text.startswith(FORMULA_SIGNS) and not NUMBER.fullmatch(text):
        return f"'{text}"
    return value


def html_table(title, headings, rows):
    """A page with one table. Everything that is passed in is escaped."""
    return format_html(
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        'body{{font-family:Arial,sans-serif}}'
        'table{{border-collapse:collapse;width:100%}}'
        'th,td{{border:1px solid #ccc;padding:8px;text-align:left}}'
        'th{{background:#eef3f7}}'
        '</style></head><body><h1>{}</h1>'
        '<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></body></html>',
        title,
        format_html_join('', '<th>{}</th>', ((heading,) for heading in headings)),
        format_html_join(
            '', '<tr>{}</tr>',
            ((format_html_join('', '<td>{}</td>', ((cell,) for cell in row)),) for row in rows),
        ),
    )
