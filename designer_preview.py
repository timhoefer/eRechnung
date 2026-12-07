"""Clickable designer pages from the same layout pass as the exported PDF."""
import base64

from zugferd import _render_pdf_document

MODULES = frozenset(('header', 'details', 'table', 'total', 'footer', 'page_footer'))


def paginated_preview(html: str) -> dict:
    document = _render_pdf_document(html)
    pages = []
    for page in document.pages:
        regions: dict[str, tuple[float, float, float, float]] = {}
        seen, text = set(), []
        # WeasyPrint 70's layout tree also drives our pagination/space checks.
        # Keep this adapter isolated; use border boxes, excluding table wrappers
        # and repeated line/text boxes for the same source element.
        for box in page._page_box.descendants():
            if getattr(box, 'text', '').strip():
                text.append(box.text)
            element = box.element
            module = element.get('data-design-module') if element is not None else None
            if module not in MODULES or element in seen or getattr(box, 'is_table_wrapper', False):
                continue
            seen.add(element)
            x, y = box.border_box_x(), box.border_box_y()
            bounds = (max(0, x), max(0, y), min(page.width, x + box.border_width()), min(page.height, y + box.border_height()))
            if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                continue
            if module in regions:
                old = regions[module]
                bounds = (min(old[0], bounds[0]), min(old[1], bounds[1]), max(old[2], bounds[2]), max(old[3], bounds[3]))
            regions[module] = bounds
        hit_areas = [{'module': key, 'x': x, 'y': y, 'width': right - x, 'height': bottom - y}
                     for key, (x, y, right, bottom) in regions.items()]
        if 'page_footer' not in regions:
            # An off footer remains reachable in the designer. Use the existing
            # bottom margin; this overlay never enters the PDF's layout or text.
            page_box = page._page_box
            top = page_box.content_box_y() + page_box.height + 6
            hit_areas.append({'module': 'page_footer', 'placeholder': True,
                              'x': page_box.content_box_x(), 'y': top,
                              'width': page_box.width, 'height': page.height - top - 12})
        pages.append({'width': page.width, 'height': page.height, 'text': ' '.join(text), 'regions': hit_areas})
    return {'pdf': base64.b64encode(document.write_pdf()).decode('ascii'), 'pages': pages}
