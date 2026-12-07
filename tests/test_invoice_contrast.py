"""Measure the rendered text against its actual inherited PDF background."""
from pathlib import Path

import pytest
from test_invoice_design import BUYER, SELLER
from weasyprint import HTML

import invoice_design as design
from invoice_core import render_invoice_preview


def _luminance(rgb):
    return sum(weight * (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4)
               for weight, value in zip((.2126, .7152, .0722), rgb, strict=True))


def _text_contrasts(box, background=(1, 1, 1)):
    fill = box.style.get('background_color')
    if fill is not None and fill.alpha:
        background = tuple(channel * fill.alpha + parent * (1 - fill.alpha)
                           for channel, parent in zip(fill.coordinates, background, strict=True))
    text = getattr(box, 'text', '').strip()
    if text:
        color = box.style['color']
        foreground = tuple(channel * color.alpha + parent * (1 - color.alpha)
                           for channel, parent in zip(color.coordinates, background, strict=True))
        low, high = sorted((_luminance(foreground), _luminance(background)))
        yield text, (high + .05) / (low + .05)
    for child in box.all_children():
        yield from _text_contrasts(child, background)


@pytest.mark.parametrize('font', ('sans', 'serif'))
@pytest.mark.parametrize('footer', ('flow', 'page'))
@pytest.mark.parametrize('stripes', ('off', 'on'))
@pytest.mark.parametrize('table,accent', [
    ('classic', '#b78b36'), ('zebra', '#b78b36'), ('band', '#b78b36'),
    ('band', '#315c85'), ('band', '#ff6b00'), ('band', '#777777'), ('band', '#ffffff'),
    ('tint', '#315c85'), ('tint', '#000000'), ('tint', '#ffffff'), ('tint', '#e7bf4f'),
])
def test_invoice_text_contrast_includes_headers_labels_and_page_counters(font, footer, stripes, table, accent):
    inv = {'number': 'CONTRAST-1', 'issue_date': '2026-12-07', 'language': 'en',
           'currency': 'EUR', 'tax_treatment': 'de_19',
           'design': design.DEFAULT | {'font': font, 'table': table, 'table_stripes': stripes, 'accent': accent,
                                       'total': 'accent', 'footer_position': footer}}
    items = [{'description': 'Design', 'quantity': '1', 'unit': 'HUR', 'unit_price': '100'}]
    html, _ = render_invoice_preview(SELLER, BUYER, inv, items)
    document = HTML(string=html, base_url=str(Path(__file__).parents[1])).render()
    contrasts = [entry for page in document.pages for entry in _text_contrasts(page._page_box)]
    texts = ' '.join(text for text, _ in contrasts)
    # Include the repeated table head and the generated margin-box text, not
    # just body labels or the settings' calculated black/white foreground.
    assert 'Description' in texts and 'Amount' in texts and 'Total due' in texts
    assert 'Page 1 of 1' in texts
    assert 'Bank' in texts and 'Email' in texts
    assert [(text, round(ratio, 2)) for text, ratio in contrasts if ratio < 4.5] == []
