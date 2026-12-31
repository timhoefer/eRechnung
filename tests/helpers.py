"""Submit invoices with the revision actually offered by their issuer's form."""
from lxml import html


def editor_client():
    """Simulate an editor tab. Its scope deliberately stays fixed across reconnects."""
    import app

    client = app.app.test_client()
    client.environ_base["HTTP_X_DATA_SCOPE"] = app.issuer_scope()
    return client


def configure_test_store(monkeypatch, root, *, base=None, config=None):
    """Point every app storage path at this test's temporary directory.

    Callers retain their own fictional records and may explicitly choose separate
    default/config paths for migration or profile tests. monkeypatch restores all
    paths after the test, including when a test fails.
    """
    import app

    root.mkdir(parents=True, exist_ok=True)
    (root / "output").mkdir(exist_ok=True)
    paths = {
        "BASE": base if base is not None else root,
        "DATA_DIR": root,
        "CONFIG_FILE": config if config is not None else root / "config.json",
        "SELLER_FILE": root / "seller.json",
        "CUSTOMERS_FILE": root / "customers.json",
        "OUTPUT_DIR": root / "output",
    }
    for name, path in paths.items():
        monkeypatch.setattr(app, name, path)
    return root


def write_invoice_pdf(document):
    """Replace placeholder PDF bytes with a real attachment matching the fixture."""
    import json

    from zugferd import build_xml

    sidecar = document.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    data.setdefault("seller", {"name": "Test Seller", "country": "DE"})
    data.setdefault("buyer", {"name": "Test Customer", "country": "DE"})
    data["buyer"].setdefault("name", "Test Customer")
    data["buyer"].setdefault("country", "DE")
    data["invoice"].setdefault("tax_treatment", "de_19")
    for item in data["items"]:
        item.setdefault("description", "Test")
    sidecar.write_text(json.dumps(data))
    document.write_bytes(pdf_with_xml(build_xml(data)))


def write_receipted_sidecar(document, data):
    """Build the receipt for a matching historical invoice fixture."""
    import json

    from invoice_archive import canonical, digest, seller_details

    identity = {key: data[key] for key in ("seller", "buyer", "invoice", "items")}
    identity.update(issuer_id=data.get("issuer_id", "default"), seller=seller_details(data["seller"]))
    documents = [document]
    if data["invoice"]["profile"] == "xrechnung":
        documents.append(document.with_suffix(".xml"))
    data.setdefault("_archive", {}).update(
        fingerprint=digest(canonical(identity)),
        sha256={path.name: digest(path.read_bytes()) for path in documents},
    )
    document.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8")


def set_archived_bank_reference(document, reference):
    """Recreate a historical payment choice and its matching archive receipt."""
    import json

    record = json.loads(document.with_suffix(".json").read_bytes())
    record["invoice"]["bank_account"] = reference
    write_receipted_sidecar(document, record)


def pdf_with_xml(xml):
    import io

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    if xml is not None:
        writer.add_attachment("factur-x.xml", xml)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def export_invoice(client, *, data, query_string=None, follow_redirects=False):
    context = {**(query_string or {}), **data}
    context = {key: context[key] for key in ("issuer", "correction_source", "doc_type") if key in context}
    response = client.get("/", query_string=context)
    fields = data.copy()
    if response.status_code == 200:
        page = html.fromstring(response.data)
        fields.setdefault("data_scope", page.xpath('//*[@id="invoice-form"]/input[@name="data_scope"]/@value')[0])
        output_scope = page.xpath('//*[@id="invoice-form"]/input[@name="output_scope"]/@value')
        if output_scope:
            fields.setdefault("output_scope", output_scope[0])
        fields["seller_revision"] = page.xpath('//*[@id="invoice-form"]/input[@name="seller_revision"]/@value')[0]
        fields.setdefault("design_revision", page.xpath('//*[@id="invoice-form"]/input[@name="design_revision"]/@value')[0])
        correction = page.xpath('//*[@id="invoice-form"]/input[@name="correction_revision"]/@value')
        if correction:
            fields.setdefault("correction_revision", correction[0])
    return confirmed_post(client, "/generate", data=fields, query_string=query_string, follow_redirects=follow_redirects)


def confirmed_post(client, *args, **kwargs):
    """Simulate a user approving the exact proposed change in lifecycle tests.

    Confirmation-specific tests deliberately use the raw Flask client instead.
    Approve at most once: a changed state or request must still surface as 428.
    """
    response = client.post(*args, **kwargs)
    if response.status_code != 428:
        return response
    if response.is_json:
        token = response.json['confirmation']['token']
    else:
        page = html.fromstring(response.data)
        token = page.xpath('//input[@name="_change_confirmation"]/@value')[0]
    headers = dict(kwargs.get('headers') or {})
    headers['X-Change-Confirmation'] = token
    return client.post(*args, **{**kwargs, 'headers': headers})


def accept_existing_archive(client):
    """Confirm a legacy external profile as displayed before the first backup."""
    page = html.fromstring(client.get("/").data)
    button = page.get_element_by_id("confirm-existing-archive")
    form = button.getparent()
    assert form.xpath('.//input[@name="confirm" and @value="yes" and @type="hidden"]')
    assert client.post(form.get("action"), data=dict(form.form_values())).status_code == 303
