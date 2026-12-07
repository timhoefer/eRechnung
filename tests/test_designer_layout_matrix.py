"""Deterministic pair coverage and print geometry with deliberately long data."""
import io
import random
from itertools import combinations, product
from pathlib import Path

import pytest
from pypdf import PdfReader

import invoice_design as design
from invoice_core import render_invoice_preview
from zugferd import _render_pdf_document

ROOT = Path(__file__).resolve().parents[1]
MM = 96 / 25.4


def pairwise_cases():
    choices = design.CHOICES | {
        "accent": ("#333333", "#ffffff", "#777777", "#f6df82"),
        "language": ("de", "en"), "logo": ("none", "square", "wide", "tall"),
        "account": ("iban", "intl"),
    }
    keys, values = list(choices), list(choices.values())
    pairs = list(combinations(range(len(keys)), 2))
    uncovered = {(i, a, j, b) for i, j in pairs for a in values[i] for b in values[j]}
    rng = random.Random(20261204)
    rows = []
    while uncovered:
        target = min(uncovered)
        candidates = []
        for _ in range(100):
            row = [rng.choice(v) for v in values]
            row[target[0]], row[target[2]] = target[1], target[3]
            covered = {(i, row[i], j, row[j]) for i, j in pairs} & uncovered
            candidates.append((len(covered), row, covered))
        _, row, covered = max(candidates, key=lambda x: x[0])
        uncovered -= covered
        rows.append(dict(zip(keys, row, strict=True)))
    # These three-way interactions directly affect available width/height.
    for group in (("font", "density", "header"), ("font", "footer_position", "page_footer_style")):
        covered = {tuple(row[key] for key in group) for row in rows}
        for combination in product(*(choices[key] for key in group)):
            if combination not in covered:
                rows.append({key: values[0] for key, values in choices.items()} | dict(zip(group, combination, strict=True)))
    return rows


CASES = pairwise_cases()


def test_matrix_covers_every_pair_of_offered_choices():
    keys = list(CASES[0])
    for a, b in combinations(keys, 2):
        expected_a = design.CHOICES.get(a, tuple({row[a] for row in CASES}))
        expected_b = design.CHOICES.get(b, tuple({row[b] for row in CASES}))
        assert {(row[a], row[b]) for row in CASES} == {(x, y) for x in expected_a for y in expected_b}
    for group in (("font", "density", "header"), ("font", "footer_position", "page_footer_style")):
        assert {tuple(row[key] for key in group) for row in CASES} == set(product(*(design.CHOICES[key] for key in group)))


def invoice_data(case, count=36):
    seller = {"name": "Beispielgesellschaft für Gestaltung und Kommunikation GmbH",
              "subtitle": "Strategie, Markenentwicklung und digitale Anwendungen",
              "address_line": "An der Alten Musterwerkstatt 123", "postcode": "10115", "city": "Berlin",
              "country": "DE", "email": "rechnungen@beispielgesellschaft-gestaltung.example",
              "web": "www.beispielgesellschaft-gestaltung.example", "phone": "+49 30 123456789-123",
              "vat_id": "DE123456789", "tax_number": "123/456/78910",
              "account_name": "Beispielgesellschaft für Gestaltung und Kommunikation GmbH",
              "bank_name": "Beispielbank für Unternehmen und Selbstständige",
              "iban": "DE02120300000000202051", "bic": "BYLADEM1001"}
    if case["logo"] != "none":
        seller["logo"] = design.preview_logo(case["logo"])
    if case["account"] == "intl":
        seller.update(bank_kind="intl", account_number="12345678901234567890", routing="123456789", swift="EXAMPLET0")
    buyer = {"name": "Nordlicht Forschung und Entwicklung für nachhaltige Technologien GmbH",
             "contact": "Projektkoordination / Abteilung für internationale Zusammenarbeit",
             "address_line": "International Business and Technology Park 123", "postcode": "SW1A 1AA",
             "city": "London", "country": "GB", "email": "projektkoordination@internationales-beispiel.example",
             "reference": "BUYER-" + "1234567890" * 5}
    inv = {"number": "2026-PROJEKT-INTERNATIONAL-123456", "issue_date": "2026-12-04", "due_date": "2026-12-18",
           "currency": "EUR", "language": case["language"], "tax_treatment": "de_19",
           "service_start": "2026-11-01", "service_end": "2026-11-30",
           "order_reference": "ORDER-" + "ABCDEFGHIJ" * 5, "discount": "10", "discount_type": "pct",
           "discount_reason": "Vereinbarter Projektnachlass für die langfristige Zusammenarbeit und gemeinsame Umsetzung",
           "prepaid": "500", "prepaid_ref": "2026-ANZAHLUNG-PROJEKT-INTERNATIONAL-123456",
           "note": "Vielen Dank für die Zusammenarbeit. Die folgenden Leistungen umfassen Konzeption, Gestaltung und technische Umsetzung.",
           "closing_note": "Bitte nennen Sie bei Rückfragen die vollständige Rechnungsnummer.\nVielen Dank für Ihr Vertrauen.",
           "payment_terms": "Bitte überweisen Sie den verbleibenden Zahlbetrag innerhalb von vierzehn Tagen unter Angabe der Rechnungsnummer auf das unten genannte Konto.",
           "design": {k: case[k] for k in design.DEFAULT if k in case}}
    items = [{"description": f"POSITION-{i:02} Konzeption und Gestaltung für die internationale Produkteinführung – Abstimmung, Dokumentation und Umsetzung. REF" + "1234567890" * 6,
              "quantity": "12.5", "unit": "HUR", "unit_price": "123456.78",
              "item_start": "2026-11-01", "item_end": "2026-11-30"} for i in range(count)]
    return seller, buyer, inv, items


def inspect_document(document, count):
    errors = []
    for index, page in enumerate(document.pages, 1):
        children = page._page_box.children
        body = next(b for b in children if b.element_tag == "html")
        text_boxes = [b for b in body.descendants() if getattr(b, "text", "").strip()]
        for b in text_boxes:
            if b.position_x < 18 * MM - 1 or b.position_x + b.width > page.width - 18 * MM + 1:
                errors.append(f"p{index} horizontal overflow: {b.text[:70]}")
            if b.position_y < 22 * MM - 1 or b.position_y + b.height > body.position_y + body.height + 1:
                errors.append(f"p{index} vertical overflow: {b.text[:70]}")
        # Text boxes on the same line must not collide across adjacent columns.
        for i, a in enumerate(text_boxes):
            for b in text_boxes[i + 1:]:
                if abs(a.position_y - b.position_y) < 1 and min(a.position_x + a.width, b.position_x + b.width) - max(a.position_x, b.position_x) > 1:
                    errors.append(f"p{index} text collision: {a.text[:30]} / {b.text[:30]}")
        footer = next((b for b in children if getattr(b, "at_keyword", "") == "@bottom-center"), None)
        if footer:
            for b in footer.descendants():
                if not getattr(b, "text", "").strip():
                    continue
                if b.position_y < body.position_y + body.height + 2 * MM or b.position_y + b.height > page.height - 6 * MM:
                    errors.append(f"p{index} footer outside reserved space: {b.text[:60]}")
                if b.position_x < 18 * MM - 1 or b.position_x + b.width > page.width - 18 * MM + 1:
                    errors.append(f"p{index} footer horizontal overflow: {b.text[:60]}")
        # Every numeric price remains intact rather than breaking in the middle.
        for b in body.descendants():
            if b.element_tag == "td" and b.element is not None and b.element.get("class") == "r":
                lines = [x for x in b.descendants() if type(x).__name__ == "LineBox"]
                if 'EUR' in ''.join(b.element.itertext()) and len(lines) > 1:
                    errors.append(f"p{index} price wraps onto {len(lines)} lines")
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    text = ''.join(''.join(p.extract_text().split()) for p in pdf.pages)
    for i in range(count):
        if text.count(f"POSITION-{i:02}") != 1:
            errors.append(f"missing or repeated item {i}")
    return sorted(set(errors))


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['font']}-{c['header']}-{c['footer_position']}-{c['page_footer_style']}")
def test_designer_pairwise_long_multipage_layout(case):
    html, _ = render_invoice_preview(*invoice_data(case))
    document = _render_pdf_document(html)
    assert len(document.pages) >= 2
    # Monospaced text legitimately needs more pages for this extreme fixture.
    # Guard against empty intervening pages instead of a font-specific page cap.
    for page in document.pages[:-1]:
        assert any('POSITION-' in getattr(box, 'text', '') for box in page._page_box.descendants())
    assert not (errors := inspect_document(document, 36)), errors[:20]
    first_page = ''.join(getattr(box, 'text', '') for box in document.pages[0]._page_box.descendants())
    assert 'POSITION-00' in first_page
    summary_pages = [index for index, page in enumerate(document.pages)
                     if any(box.element is not None and box.element.get('class') == 'invoice-end'
                            for box in page._page_box.descendants())]
    assert len(summary_pages) == 1, 'Keep totals, payment terms and sign-off on the same page'
    # Rendered text must include the complete data, even when it wraps.
    seller, buyer, inv, _ = invoice_data(case)
    page_texts = [''.join(p.extract_text().split()) for p in PdfReader(io.BytesIO(document.write_pdf())).pages]
    all_text = ''.join(page_texts)
    for value in (seller['name'], seller['email'], seller['bank_name'], buyer['name'], buyer['reference'], inv['order_reference'], inv['prepaid_ref']):
        assert ''.join(value.split()) in all_text
    if case['footer_position'] == 'page':
        for text in page_texts:
            for value in (seller['name'], seller['bank_name'], seller['email']):
                assert ''.join(value.split()) in text, 'Page footer details must repeat on every page'


@pytest.mark.parametrize("font", design.CHOICES["font"])
@pytest.mark.parametrize("long", (False, True))
@pytest.mark.parametrize("density", design.CHOICES["density"])
def test_compact_header_prefers_one_line_and_keeps_name_above_long_details(font, long, density):
    case = CASES[0] | {"font": font, "density": density, "header": "line", "footer_position": "page", "logo": "none"}
    seller, buyer, inv, _ = invoice_data(case)
    if not long:
        seller = {"name": "Designstudio · Beispiel", "address_line": "Musterstraße 12", "postcode": "10115", "city": "Berlin", "country": "DE", "phone": "+4930123456", "email": "studio@example.com"}
        buyer = buyer | {"country": "DE"}
    html, _ = render_invoice_preview(seller, buyer, inv, [])
    document = _render_pdf_document(html)
    blocks = {}
    for box in document.pages[0]._page_box.descendants():
        if box.element is not None:
            blocks.setdefault(box.element.get('class'), box)
    header, name, facts = (blocks[k] for k in ('compact-sender', 'compact-name', 'compact-facts'))
    assert header.element.get('data-inline') == ('false' if long else 'true')
    if long:
        assert name.position_y + name.height < facts.position_y
    else:
        assert name.position_y == pytest.approx(facts.position_y, abs=.2)
        assert name.position_x + name.width < facts.position_x
        lines = [box for box in header.descendants() if getattr(box, 'text', '').strip()]
        assert max(box.position_y for box in lines) - min(box.position_y for box in lines) < 1
    assert not inspect_document(document, 0)


def test_accent_foreground_remains_readable_for_gray_and_saturated_colors():
    def luminance(rgb):
        return sum(weight * (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4)
                   for weight, value in zip((.2126, .7152, .0722), rgb, strict=True))
    colors = [(gray,) * 3 for gray in range(256)] + list(product(range(0, 256, 17), repeat=3))
    colors += [(255, 107, 0), (237, 112, 45)]  # Orange examples from the designer review.
    for rgb in colors:
        accent = '#' + ''.join(f'{channel:02x}' for channel in rgb)
        settings = design.render_style({"accent": accent})
        foreground = tuple(int(settings['on_accent'][i:i + 2], 16) / 255 for i in (1, 3, 5))
        l1, l2 = sorted((luminance(foreground), luminance(tuple(channel / 255 for channel in rgb))))
        assert (l2 + .05) / (l1 + .05) >= 4.5, accent


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['font']}-{c['header']}-{c['footer_position']}")
def test_designer_short_invoices_keep_the_same_layout_guards(case):
    from test_invoice_design import BUYER, SELLER

    seller, _, inv, _ = invoice_data(case)
    seller = SELLER | {key: seller[key] for key in ('logo',) if key in seller}
    inv.update(number='SHORT-1', note='', order_reference='', prepaid='50', prepaid_ref='', discount_reason='', closing_note='',
               payment_terms='Zahlbar innerhalb von 14 Tagen.')
    items = [{"description": "POSITION-00 Gestaltung und Umsetzung", "quantity": "2", "unit": "HUR", "unit_price": "95"}]
    html, _ = render_invoice_preview(seller, BUYER, inv, items)
    document = _render_pdf_document(html)
    assert len(document.pages) == 1
    assert not (errors := inspect_document(document, 1)), errors


def spacing_invoice(settings):
    from test_invoice_design import SELLER

    buyer = {"name": "Beispielkunde", "address_line": "Musterstraße 2", "postcode": "10115", "city": "Berlin", "country": "DE"}
    inv = {"number": "SPACING-1", "issue_date": "2026-12-04", "due_date": "2026-12-18", "currency": "EUR", "language": "de",
           "tax_treatment": "de_19", "payment_terms": "Zahlbar innerhalb von 14 Tagen.", "design": settings}
    items = [{"description": "Beispielleistung", "quantity": "2", "unit": "HUR", "unit_price": "95"}]
    return SELLER | {"logo": design.preview_logo('wide')}, buyer, inv, items


def curated_invoice(identity, scenario, language):
    settings = design.BUNDLED[identity]
    if scenario == 'long_details':
        return invoice_data(settings | {'language': language, 'logo': 'tall', 'account': 'intl'}, count=12)
    seller, buyer, inv, _ = spacing_invoice(settings)
    inv.update(language=language, number='2026-001')
    count = 3 if scenario == 'short' else 32
    items = [{'description': f'POSITION-{i:02} ' + ('Design and implementation' if language == 'en' else 'Konzeption und Gestaltung'),
              'quantity': '2', 'unit': 'HUR', 'unit_price': '95'} for i in range(count)]
    return seller, buyer, inv, items


@pytest.mark.parametrize('logo', ('none', 'square', 'wide', 'tall'))
@pytest.mark.parametrize('size', design.CHOICES['logo_size'])
@pytest.mark.parametrize('alignment', ('left', 'right'))
def test_split_header_places_logo_and_sender_above_customer(logo, size, alignment):
    settings = design.DEFAULT | {'header': 'split', 'logo_size': size,
                                 'logo_align': 'right', 'sender_align': alignment}
    seller, buyer, inv, items = spacing_invoice(settings)
    items = [item | {'description': f'POSITION-{index:02} {item["description"]}'}
             for index, item in enumerate(items)]
    seller = seller | {'logo': design.preview_logo(logo),
                       'address_line': 'An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss'}
    document = _render_pdf_document(render_invoice_preview(seller, buyer, inv, items)[0])
    assert len(document.pages) == 1
    assert not (errors := inspect_document(document, len(items))), errors
    boxes = list(document.pages[0]._page_box.descendants())
    def block(name):
        return next(b for b in boxes if b.element is not None and b.element.get('class') == name)
    head, sender, recipient = (block(name) for name in ('head', 'sender', 'recipient'))
    assert sender.border_box_x() + sender.border_width() == pytest.approx(head.content_box_x() + head.width, abs=.2)
    assert recipient.border_box_x() == pytest.approx(head.content_box_x(), abs=.2)
    assert recipient.border_box_y() >= sender.border_box_y() + sender.border_height() + 5.9 * MM
    if logo != 'none':
        brand = block('brand-mark')
        image = next(b for b in brand.descendants() if b.element_tag == 'img')
        assert image.border_box_x() == pytest.approx(head.content_box_x(), abs=.2)
        assert image.border_box_x() + image.border_width() < sender.border_box_x()
        assert recipient.border_box_y() >= image.border_box_y() + image.border_height() + 5.9 * MM
    else:
        assert not any(b.element is not None and b.element.get('class') == 'brand-mark' for b in boxes)


@pytest.mark.parametrize('identity', design.BUNDLED)
@pytest.mark.parametrize('scenario', ('short', 'long', 'long_details'))
@pytest.mark.parametrize('language', ('de', 'en'))
def test_curated_templates_keep_complete_readable_pages(identity, scenario, language):
    data = curated_invoice(identity, scenario, language)
    html, _ = render_invoice_preview(*data)
    document = _render_pdf_document(html)
    assert not (errors := inspect_document(document, len(data[3]))), errors[:20]
    assert len(document.pages) == 1 if scenario == 'short' else len(document.pages) > 1
    summary_pages = [i for i, page in enumerate(document.pages)
                     if any(box.element is not None and box.element.get('class') == 'invoice-end'
                            for box in page._page_box.descendants())]
    assert summary_pages == [len(document.pages) - 1]
    texts = [''.join(p.extract_text().split()) for p in PdfReader(io.BytesIO(document.write_pdf())).pages]
    assert all('POSITION-' in text or i == len(texts) - 1 for i, text in enumerate(texts))
    row_pages = {}
    for i, page in enumerate(document.pages):
        for box in page._page_box.descendants():
            if box.element is not None and box.element.get('class') == 'items':
                for row in box.descendants():
                    if row.element_tag == 'tr' and row.children and row.children[0].element_tag == 'td':
                        row_pages.setdefault(row.element, set()).add(i)
    assert all(len(pages) == 1 for pages in row_pages.values()), 'Ordinary positions remain intact'
    if scenario == 'long':
        assert 'POSITION-30' in texts[-1] and 'POSITION-31' in texts[-1]
    if data[2]['design']['footer_position'] == 'page':
        for text in texts:
            assert ''.join(data[0]['email'].split()) in text


@pytest.mark.parametrize('alignment', design.CHOICES['page_footer_vertical_align'])
def test_tall_sender_and_narrow_details_keep_first_position_on_cover(alignment):
    settings = design.DEFAULT | {'font': 'serif', 'density': 'airy', 'header_line': 'bottom',
                                 'header_line_style': 'hatched', 'header_line_gap': 'near',
                                 'details': 'right', 'details_align': 'left', 'details_position': 'center',
                                 'details_line': 'bottom', 'details_line_width': '25',
                                 'details_line_style': 'hatched', 'details_line_gap': 'far',
                                 'footer_position': 'page', 'page_footer_style': 'two_columns',
                                 'page_footer_line_gap': 'far', 'page_footer_vertical_align': alignment,
                                 'language': 'de', 'logo': 'wide', 'account': 'iban'}
    document = _render_pdf_document(render_invoice_preview(*invoice_data(settings))[0])
    assert not (errors := inspect_document(document, 36)), errors[:20]
    first_page = ''.join(getattr(box, 'text', '') for box in document.pages[0]._page_box.descendants())
    assert 'POSITION-00' in first_page


def test_oversized_position_can_still_continue_across_pages_without_losing_text():
    seller, buyer, inv, items = curated_invoice('compact-v1', 'short', 'en')
    description = 'POSITION-00 ' + ' '.join(f'DETAIL{i:04}' for i in range(400))
    items = [items[0] | {'description': description}]
    html, _ = render_invoice_preview(seller, buyer, inv, items)
    document = _render_pdf_document(html)
    assert 2 <= len(document.pages) <= 6
    assert not (errors := inspect_document(document, 1)), errors
    text = ''.join(''.join(p.extract_text().split()) for p in PdfReader(io.BytesIO(document.write_pdf())).pages)
    for i in range(400):
        assert text.count(f'DETAIL{i:04}') == 1


def spacing_boxes(settings):
    html, _ = render_invoice_preview(*spacing_invoice(settings))
    document = _render_pdf_document(html)
    assert len(document.pages) == 1
    result = {}
    for box in document.pages[0]._page_box.descendants():
        if box.element is None:
            continue
        key = box.element.get('data-design-module') or box.element.get('class')
        if key in ('header', 'details', 'table', 'total', 'footer', 'brand-mark', 'head', 'sender', 'recipient', 'no', 'date', 'intro', 'grand'):
            result.setdefault(key, (box.border_box_x(), box.border_box_y(), box.border_width(), box.border_height()))
    return result


@pytest.mark.parametrize('alignment', design.CHOICES['compact_align'])
@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('density', design.CHOICES['density'])
@pytest.mark.parametrize('long', (False, True))
def test_compact_header_alignment_uses_available_width_without_overflow(alignment, font, density, long):
    settings = design.DEFAULT | {'header': 'line', 'compact_align': alignment, 'font': font, 'density': density}
    seller, buyer, inv, items = spacing_invoice(settings)
    seller.pop('logo')
    if long:
        seller.update(name='Beispielgesellschaft für Gestaltung und Kommunikation GmbH',
                      address_line='An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss',
                      email='rechnungen@beispielgesellschaft-gestaltung.example',
                      web='www.beispielgesellschaft-gestaltung.example')
    html, _ = render_invoice_preview(seller, buyer, inv, items)
    document = _render_pdf_document(html)
    assert len(document.pages) == 1
    blocks = {}
    for box in document.pages[0]._page_box.descendants():
        if box.element is not None:
            blocks.setdefault(box.element.get('class'), box)
    header, name, facts = (blocks[key] for key in ('compact-sender', 'compact-name', 'compact-facts'))
    inline = header.element.get('data-inline') == 'true'
    if long:
        assert not inline
    # All tax/contact fields may wrap even with a short address at fixed 8 pt.
    # The simpler single-line example is covered above for every offered font.
    assert all(box.style['font_size'] == pytest.approx(8 * 96 / 72)
               for box in header.descendants() if getattr(box, 'text', '').strip())
    left, right = header.content_box_x(), header.content_box_x() + header.width

    def edges(box):
        texts = [b for b in box.descendants() if getattr(b, 'text', '').strip()]
        return min(b.position_x for b in texts), max(b.position_x + b.width for b in texts)

    start, end = edges(header)
    assert start >= left - .2 and end <= right + .2
    if alignment == 'left':
        assert start == pytest.approx(left, abs=.2)
    elif alignment == 'right':
        assert end == pytest.approx(right, abs=.2)
    elif alignment == 'center':
        assert (start + end) / 2 == pytest.approx((left + right) / 2, abs=.2)
    else:
        assert edges(name)[0] == pytest.approx(left, abs=.2)
        assert edges(facts)[1] == pytest.approx(right, abs=.2)
    if not inline:
        assert name.border_box_y() + name.border_height() < facts.border_box_y()
        if long:
            lines = [box for box in facts.descendants() if getattr(box, 'text', '').strip()]
            assert max(box.position_y for box in lines) - min(box.position_y for box in lines) > 5
    else:
        assert name.position_y == pytest.approx(facts.position_y, abs=.2)
        assert edges(name)[1] < edges(facts)[0]
        texts = [b for b in header.descendants() if getattr(b, 'text', '').strip()]
        assert max(b.position_y for b in texts) - min(b.position_y for b in texts) < 1


@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('density', design.CHOICES['density'])
@pytest.mark.parametrize('language', ('de', 'en'))
@pytest.mark.parametrize('text_align', ('left', 'right'))
@pytest.mark.parametrize('content', ('number', 'wrapped_number', 'extra', 'long'))
def test_side_by_side_vertical_alignment_matches_last_baselines_and_keeps_columns(font, density, language, text_align, content):
    original = None
    for alignment in design.CHOICES['details_vertical_align']:
        settings = design.DEFAULT | {'details': 'row', 'details_align': text_align, 'details_vertical_align': alignment, 'font': font, 'density': density}
        seller, buyer, inv, items = spacing_invoice(settings)
        inv['language'] = language
        if content == 'extra':
            inv.update(number='2026-001', order_reference='ORDER-2026-0187', ref_number='2026-042', ref_date='2026-11-02',
                       service_start='2026-11-01', service_end='2026-11-30')
            buyer['reference'] = 'PROJECT-2026-0042'
        elif content == 'long':
            inv.update(number='2026-PROJECT-' + '1234567890' * 3, order_reference='ORDER-' + 'ABCDEFG' * 8)
            buyer['reference'] = 'BUYER-' + '1234567890' * 5
            items *= 32
        elif content == 'wrapped_number':
            inv['number'] = '2026-PROJECT-' + '1234567890' * 5
        html, _ = render_invoice_preview(seller, buyer, inv, items)
        document = _render_pdf_document(html)
        boxes = {}
        for box in document.pages[0]._page_box.descendants():
            if box.element is not None:
                boxes.setdefault(box.element.get('class'), box)
        row, identifiers, dates = (boxes[key] for key in ('invoice-details-columns', 'invoice-identifiers', 'invoice-dates'))
        if content == 'number':
            assert dates.height > identifiers.height + 1
        elif content != 'wrapped_number':
            assert identifiers.height > dates.height + 1
        if alignment == 'bottom':
            def last_baseline(column):
                lines = [box for box in column.descendants() if type(box).__name__ == 'LineBox']
                return lines[-1].position_y + lines[-1].baseline
            assert last_baseline(identifiers) == pytest.approx(last_baseline(dates), abs=.1)
        else:
            for column in (identifiers, dates):
                free = row.height - column.height
                expected = row.content_box_y() + free * {'top': 0, 'middle': .5}[alignment]
                assert column.border_box_y() == pytest.approx(expected, abs=.1)
        edges = [(column.content_box_x(), column.width) for column in (identifiers, dates)]
        # A larger final line may extend slightly below the shared baseline.
        # Only that extra depth should move following content on the same page.
        geometry = []
        for page in document.pages:
            geometry.append([(b.element.get('class'), b.border_box_y(), b.border_height())
                             for b in page._page_box.descendants()
                             if b.element is not None and b.element.get('class') in ('invoice-line', 'intro', 'items', 'totals', 'payment-end')])
        if original is None:
            original = geometry
            original_height, original_edges = row.height, edges
        for edge, original_edge in zip(edges, original_edges, strict=True):
            assert edge == pytest.approx(original_edge, abs=.1)
        extra_depth = row.height - original_height
        for page_index, (before_page, after_page) in enumerate(zip(original, geometry, strict=True)):
            for before, after in zip(before_page, after_page, strict=True):
                assert after[0] == before[0]
                expected_y, expected_height = before[1:]
                if page_index == 0:
                    if before[0] == 'invoice-line':
                        expected_height += extra_depth
                    else:
                        expected_y += extra_depth
                assert after[1:] == pytest.approx((expected_y, expected_height), abs=.1)


@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('key,settings,child,parent', [
    ('recipient_position', {'header': 'line'}, 'recipient', 'head'),
    ('recipient_position', {'header': 'center'}, 'recipient', 'head'),
    ('details_position', {'details': 'right', 'details_align': 'left'}, 'invoice-details-block', 'invoice-line'),
    ('details_position', {'details': 'right', 'details_align': 'right'}, 'invoice-details-block', 'invoice-line'),
    ('signoff_position', {'footer': 'stacked'}, 'signoff', 'payment-end'),
    ('signoff_position', {'footer': 'compact'}, 'signoff', 'payment-end'),
    ('signoff_position', {'footer_position': 'page'}, 'signoff', 'payment-end'),
])
def test_narrow_blocks_move_without_realigning_their_text(font, key, settings, child, parent):
    original = None
    for alignment in ('left', 'center', 'right'):
        html, _ = render_invoice_preview(*spacing_invoice(design.DEFAULT | settings | {'font': font, key: alignment}))
        doc = _render_pdf_document(html)
        blocks = {}
        for b in doc.pages[0]._page_box.descendants():
            if b.element is not None:
                blocks.setdefault(b.element.get('class'), b)
        block, container = blocks[child], blocks[parent]
        free = container.width - block.border_width()
        assert free > 20
        assert block.border_box_x() == pytest.approx(container.content_box_x() + free * {'left': 0, 'center': .5, 'right': 1}[alignment], abs=.2)
        text = [(b.text, b.position_x - block.border_box_x(), b.position_y - block.border_box_y())
                for b in block.descendants() if getattr(b, 'text', '').strip()]
        if original is None:
            original = text
        for before, after in zip(original, text, strict=True):
            assert before[0] == after[0]
            assert before[1:] == pytest.approx(after[1:], abs=.2)


@pytest.mark.parametrize('density', design.CHOICES['density'])
@pytest.mark.parametrize('pattern', ('solid', 'hatched'))
def test_rule_distance_scales_with_global_spacing_and_reserves_footer_space(density, pattern):
    heights = []
    for distance in ('near', 'balanced', 'far'):
        settings = design.DEFAULT | {'density': density, 'footer_position': 'page'}
        settings.update({f'{block}_line{suffix}': value for block in design.LINE_BLOCKS
                         for suffix, value in [('', 'both'), ('_gap', distance), ('_style', pattern)]})
        seller, buyer, inv, items = spacing_invoice(settings)
        html, _ = render_invoice_preview(seller, buyer, inv, items)
        doc = _render_pdf_document(html)
        assert not (errors := inspect_document(doc, 0)), errors
        blocks = {}
        for b in doc.pages[0]._page_box.descendants():
            if b.element is not None:
                key = 'header' if b.element.get('data-design-module') == 'header' else b.element.get('class')
                blocks.setdefault(key, b)
        gap = {'near': 1.5, 'balanced': 3, 'far': 6}[distance] * {'compact': .75, 'standard': 1, 'airy': 1.25}[density] * MM
        for key in ('header', 'invoice-line', 'page-footer'):
            block = blocks[key]
            for edge in ('top', 'bottom'):
                inset = getattr(block, f'padding_{edge}') + getattr(block, f'border_{edge}_width')
                assert inset == pytest.approx(gap + (0 if key == 'invoice-line' else 1), abs=.2)
        heights.append([blocks[k].border_height() for k in ('header', 'invoice-line', 'page-footer')])
    for near, balanced, far in zip(*heights, strict=True):
        assert near < balanced < far


@pytest.mark.parametrize('style', design.CHOICES['page_footer_style'])
@pytest.mark.parametrize('font', design.CHOICES['font'])
def test_page_footer_spacing_has_visible_effect_in_every_style(style, font):
    heights = []
    leading = []
    for density in ('compact', 'standard', 'airy'):
        settings = design.DEFAULT | {'footer_position': 'page', 'page_footer_style': style, 'font': font, 'density': density}
        doc = _render_pdf_document(render_invoice_preview(*spacing_invoice(settings))[0])
        footer = next(b for b in doc.pages[0]._page_box.descendants()
                      if b.element is not None and b.element.get('class') == 'page-footer')
        heights.append(footer.border_height())
        assert footer.style['font_size'] == pytest.approx(7 * 96 / 72)
        leading.append(footer.style['line_height'])
    assert heights[0] + 5 < heights[1] < heights[2] - 5
    assert leading[0] < leading[1] < leading[2]


@pytest.mark.parametrize('style', ('columns', 'two_columns'))
@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('tall_bank', (False, True))
def test_footer_vertical_alignment_moves_shorter_columns_on_every_page(style, font, tall_bank):
    original = None
    for alignment, factor in [('top', 0), ('middle', .5), ('bottom', 1)]:
        settings = design.DEFAULT | {'footer_position': 'page', 'page_footer_style': style, 'font': font,
                                     'page_footer_vertical_align': alignment, 'page_footer_line': 'both'}
        seller, buyer, inv, items = spacing_invoice(settings)
        seller['bic'] = 'BYLADEM1001'
        if tall_bank:
            seller['bank_name'] = 'International Example Bank for Design and Communication ' * 5
        document = _render_pdf_document(render_invoice_preview(seller, buyer, inv, items * 32)[0])
        assert len(document.pages) > 1
        geometry = []
        for page in document.pages:
            footer = next(b for b in page._page_box.descendants()
                          if b.element is not None and b.element.get('class') == 'page-footer')
            table = next(b for b in footer.descendants()
                         if type(b).__name__ == 'TableBox' and b.element.get('class') == 'footer-columns')
            row = table.children[0].children[0]
            assert len(row.children) == (2 if style == 'two_columns' else 3)
            heights = [cell.height for cell in row.children]
            assert max(heights) - min(heights) > 5, 'Exercise visibly different column heights'
            if tall_bank:
                assert heights[1] > heights[0]
            for cell in row.children:
                assert cell.content_box_y() == pytest.approx(row.position_y + (row.height - cell.height) * factor, abs=.2)
                assert cell.content_box_y() + cell.height <= row.position_y + row.height + .2
            geometry.append((page._page_box.height, footer.border_box_y(), footer.border_height(), row.height))
            assert footer.border_box_y() + footer.border_height() <= page.height - 12 * 96 / 25.4 + .1
        if original is None:
            original = geometry
        else:
            assert len(geometry) == len(original)
            for before, after in zip(original, geometry, strict=True):
                assert after == pytest.approx(before, abs=.2)


@pytest.mark.parametrize('font', design.CHOICES['font'])
def test_decorative_choices_do_not_move_other_invoice_content(font):
    base = design.DEFAULT | {'font': font}
    original = spacing_boxes(base)
    choices = [('accent', '#315c85')] + [(key, value) for key in ('table', 'table_stripes', 'total') for value in design.CHOICES[key]]
    for key, value in choices:
        changed = spacing_boxes(base | {key: value})
        for region, geometry in original.items():
            assert changed[region] == pytest.approx(geometry, abs=.1), (key, value, region)


def test_line_patterns_and_weights_keep_content_and_page_breaks_stable():
    settings = design.DEFAULT | {'footer_position': 'page', **{f'{block}_line': 'both' for block in design.LINE_BLOCKS}}

    def render(settings):
        seller, buyer, inv, items = spacing_invoice(settings)
        html, _ = render_invoice_preview(seller, buyer, inv, items * 32)
        return _render_pdf_document(html)

    def text_geometry(doc):
        return [[(box.text, box.position_x, box.position_y) for box in page._page_box.descendants()
                 if getattr(box, 'text', '').strip()] for page in doc.pages]

    original = text_geometry(render(settings))
    assert len(original) > 1
    for style, weight in product(design.CHOICES['header_line_style'], design.CHOICES['header_line_weight']):
        changed = settings | {f'{block}_line_{key}': value for block in design.LINE_BLOCKS for key, value in [('style', style), ('weight', weight)]}
        doc = render(changed)
        actual = text_geometry(doc)
        assert len(actual) == len(original), (style, weight)
        for before, after in zip(original, actual, strict=True):
            assert [b[0] for b in after] == [b[0] for b in before]
            for a, b in zip(after, before, strict=True):
                assert a[1:] == pytest.approx(b[1:], abs=.1), (style, weight, a[0])
        # Exercise the PDF paint path as well as layout, including gradients.
        assert len(doc.write_pdf()) > 1000


@pytest.mark.parametrize('key,value', [(key, value) for key in ('header', 'sender_align', 'recipient_align', 'logo_align', 'logo_size', 'details', 'details_align', 'footer', 'page_footer_style', 'font', 'density') for value in design.CHOICES[key]])
def test_variants_keep_section_boundaries_and_gaps(key, value):
    settings = design.DEFAULT | {key: value}
    if key == 'page_footer_style':
        settings['footer_position'] = 'page'
    if key == 'details_align':
        settings['details'] = 'right'
    boxes = spacing_boxes(settings)
    assert boxes['header'][:2] == pytest.approx((18 * MM, 22 * MM), abs=.1)
    scale = {'compact': .75, 'standard': 1, 'airy': 1.25}[settings['density']]
    for before, after, gap in [('brand-mark', 'head', 5), ('header', 'details', 10), ('details', 'intro', 12),
                               ('intro', 'table', 5), ('table', 'total', 0), ('total', 'footer', 6), ('no', 'date', 1)]:
        if settings['header'] == 'split' and (before, after) == ('brand-mark', 'head'):
            assert boxes['brand-mark'][1] == pytest.approx(boxes['head'][1], abs=.1)
            upper_bottom = max(boxes[part][1] + boxes[part][3] for part in ('brand-mark', 'sender'))
            # The address's first text line may add its own small outer margin.
            assert 6 * scale * MM - .1 <= boxes['recipient'][1] - upper_bottom <= (6 * scale + .3) * MM + .1
            continue
        if settings['details'] == 'row' and (before, after) == ('no', 'date'):
            assert boxes['no'][1] == pytest.approx(boxes['date'][1], abs=.1)
            continue
        actual = boxes[after][1] - boxes[before][1] - boxes[before][3]
        expected = 7 if settings['density'] == 'compact' and before == 'details' else gap * scale
        assert actual == pytest.approx(expected * MM, abs=.1), (key, value, before, after)


@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('footer_position', ('flow', 'page'))
@pytest.mark.parametrize('count', (1, 32))
def test_compact_arrangements_follow_global_spacing(font, footer_position, count):
    measurements = []
    for density in ('compact', 'standard', 'airy'):
        case = design.DEFAULT | {'font': font, 'density': density, 'header': 'line', 'footer': 'compact',
                                 'footer_position': footer_position, 'page_footer_style': 'compact',
                                 'language': 'de', 'logo': 'none', 'account': 'iban'}
        html, _ = render_invoice_preview(*invoice_data(case, count=count))
        document = _render_pdf_document(html)
        assert not (errors := inspect_document(document, count)), errors[:20]
        if count == 32:
            assert len(document.pages) > 1
        boxes = {}
        for page in document.pages:
            for box in page._page_box.descendants():
                if box.element is not None:
                    boxes.setdefault(box.element.get('class'), box)
        header, name, facts = (boxes[key] for key in ('compact-sender', 'compact-name', 'compact-facts'))
        assert header.element.get('data-inline') == 'false'
        metrics = [header.border_height(), facts.border_box_y() - name.border_box_y() - name.border_height()]
        if footer_position == 'flow':
            pay, signoff = boxes['pay'], boxes['signoff']
            metrics += [pay.border_height(), signoff.border_box_y() - pay.border_box_y() - pay.border_height()]
        else:
            metrics += [boxes['page-footer'].border_height()]
        measurements.append(metrics)
    for compact, balanced, airy in zip(*measurements, strict=True):
        assert compact < balanced < airy, measurements


@pytest.mark.parametrize("footer", design.CHOICES["footer"])
@pytest.mark.parametrize("font", design.CHOICES["font"])
@pytest.mark.parametrize("count", [1, 32])
def test_long_custom_signoff_wraps_without_collisions(footer, font, count):
    signoff = "Mit herzlichen Grüßen und bestem Dank für die vertrauensvolle Zusammenarbeit und Ihr Interesse an unseren Leistungen"
    case = CASES[0] | {"font": font, "footer": footer, "footer_position": "flow", "logo": "none", "signoff": signoff}
    html, _ = render_invoice_preview(*invoice_data(case, count=count))
    document = _render_pdf_document(html)
    assert not (errors := inspect_document(document, count)), errors[:20]
    texts = [''.join(p.extract_text().split()) for p in PdfReader(io.BytesIO(document.write_pdf())).pages]
    assert ''.join(signoff.split()) in texts[-1]
    assert ''.join(invoice_data(case)[0]['name'].split()) in texts[-1]


@pytest.mark.parametrize('payment_terms', ('', 'Zahlbar innerhalb von 14 Tagen.'))
def test_two_column_signoff_keeps_right_edge_without_bank_details(payment_terms):
    edges = []
    for with_bank in (True, False):
        seller, buyer, inv, items = curated_invoice('clear-v1', 'short', 'de')
        inv = inv | {'payment_terms': payment_terms,
                     'design': inv['design'] | {'footer_position': 'flow'}}
        if not with_bank:
            seller = {key: value for key, value in seller.items()
                      if key not in ('iban', 'bic', 'bank_name', 'account_name')}
        html, _ = render_invoice_preview(seller, buyer, inv, items)
        document = _render_pdf_document(html)
        assert len(document.pages) == 1
        boxes = list(document.pages[0]._page_box.descendants())
        closing = next(b for b in boxes if b.element is not None and b.element.get('class') == 'payment-end')
        signoff = next(b for b in boxes if b.element is not None and b.element.get('class') == 'signoff')
        # Auto margins are outside position_x in the print layout engine.
        edge = signoff.border_box_x() + signoff.border_width()
        assert edge == pytest.approx(closing.content_box_x() + closing.width, abs=.2)
        edges.append(edge)
        assert not inspect_document(document, len(items))
    assert edges[0] == pytest.approx(edges[1], abs=.2)
