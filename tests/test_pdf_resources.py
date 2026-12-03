"""PDF resources stay offline, including nested SVG content and CSS imports."""
import base64
import io
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from zugferd import _pdf_url_fetcher, render_html_pdf


def data_uri(data, mime='image/svg+xml'):
    return 'data:' + mime + ';base64,' + base64.b64encode(data).decode()


@pytest.mark.parametrize('url', [
    'https://review.invalid/logo.png', 'http://127.0.0.1:1234/private',
    'ftp://review.invalid/image.png', 'file:///etc/passwd',
    'file://review.invalid/share/logo.png',
])
def test_fetcher_blocks_external_resources_before_opening_them(url, monkeypatch):
    from weasyprint.urls import URLFetcher

    def forbidden(*args, **kwargs):
        pytest.fail('A blocked URL reached the underlying loader')
    monkeypatch.setattr(URLFetcher, 'fetch', forbidden)
    with pytest.raises(ValueError, match='embedded data or bundled fonts'):
        _pdf_url_fetcher().fetch(url)


@pytest.mark.parametrize('pdf_a', [False, True])
def test_nested_svg_external_images_and_css_never_reach_loader(tmp_path, monkeypatch, pdf_a):
    from weasyprint.urls import URLFetcher

    private_image = tmp_path / 'private.png'
    Image.new('RGB', (10, 10), 'red').save(private_image)
    nested = data_uri(b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><image href="https://review.invalid/nested.png" width="10" height="10"/></svg>')
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
           f'<image href="{private_image.as_uri()}" width="10" height="10"/>'
           '<image href="https://review.invalid/logo.png" width="10" height="10"/>'
           f'<image href="{nested}" width="10" height="10"/>'
           '<rect x="20" y="20" width="50" height="50" fill="blue"/></svg>')
    seen = []
    original = URLFetcher.fetch

    def observe(self, url, headers=None):
        seen.append(url)
        assert url.startswith('data:') or url.endswith('IBMPlexSans-400.woff2')
        return original(self, url, headers)

    monkeypatch.setattr(URLFetcher, 'fetch', observe)
    markup = ('<style>@import url("https://review.invalid/remote.css"); '
              '@font-face {font-family: Plex; src: url("static/fonts/IBMPlexSans-400.woff2");}'
              'body {font-family: Plex}</style>'
              f'<img src="{data_uri(svg.encode())}"><p>Fiktive Rechnung: Tëst 123</p>')
    pdf = PdfReader(io.BytesIO(render_html_pdf(markup, pdf_a=pdf_a)))
    assert 'Fiktive Rechnung: Tëst 123' in pdf.pages[0].extract_text()
    assert any(url.endswith('IBMPlexSans-400.woff2') for url in seen)
    assert nested in seen  # The restriction applies inside nested SVGs, too.
    fonts = pdf.pages[0]['/Resources']['/Font'].values()
    assert any('Plex' in str(font.get_object()['/BaseFont']) for font in fonts)


@pytest.mark.parametrize('kind', ['png', 'jpeg', 'svg'])
def test_embedded_logos_still_render(kind):
    if kind == 'svg':
        raw = b'<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><rect width="50" height="50" fill="red"/></svg>'
        mime = 'image/svg+xml'
    else:
        output = io.BytesIO()
        Image.new('RGB', (20, 20), 'red').save(output, format=kind.upper())
        raw, mime = output.getvalue(), 'image/' + kind
    pdf = PdfReader(io.BytesIO(render_html_pdf(f'<img src="{data_uri(raw, mime)}">')))
    page = pdf.pages[0]
    if kind != 'svg':
        assert len(page.images) == 1
    else:
        assert b' re' in page.get_contents().get_data()  # The SVG rectangle is painted.


def test_resource_allowlist_does_not_allow_neighboring_files_or_traversal(tmp_path):
    import zugferd
    fonts = Path(zugferd.__file__).resolve().parent / 'static' / 'fonts'
    for url in [(fonts / '../../app.py').as_uri(), (tmp_path / 'IBMPlexSans-400.woff2').as_uri()]:
        with pytest.raises(ValueError):
            _pdf_url_fetcher().fetch(url)
