// The editor reads one source per navigation. Prepare the complete draft
// before touching controls, so an unusable handoff cannot partially override
// an archive, its customer identity or its review prompts.
window.EditorDrafts = (() => {
  "use strict";

  function key() {
    const base = "erechnung:lang:" + (window.ISSUER_SCOPE || "legacy") + ":" + (window.ISSUER_ID || "default");
    if (window.REVISION_TICKET) return base + ":revision:" + window.REVISION_TICKET;
    return window.CORRECTION_SOURCE ? base + ":correction:" + window.CORRECTION_SOURCE : base;
  }

  // Disabled inputs are not invoice data. Preserve them on navigation and
  // under a separate name on the export POST in case the editor comes back.
  const inactive = ["due_date", "ref_number", "ref_date", "_auto_ref_number"];
  const disabled = inactive.map(name => `[name="${name}"]:disabled`).join(", ");

  function save(form, customerIdentity) {
    if (!form) return window.InvoiceDraft.save(key(), null);
    const data = window.InvoiceDraft.snapshot(form);
    data._customer_identity = [customerIdentity];
    if (document.getElementById("export-design-conflict")?.hidden === false) data._review_design = ["1"];
    for (const input of form.querySelectorAll(disabled)) data[input.name] = [input.value];
    return window.InvoiceDraft.save(key(), data);
  }

  function prepareExport(form) {
    // The POST supersedes any saved view. A successful export must leave
    // neither the current form nor its settings for the next invoice.
    try { window.InvoiceDraft.clear(key()); }
    catch { /* Export also works without session storage. */ }
    form.addEventListener("formdata", appendInactive, {once: true});
  }

  function appendInactive({target, formData}) {
    for (const input of target.querySelectorAll(disabled)) {
      formData.set("_draft_" + input.name, input.value);
    }
  }

  const serverFields = new Set(["issuer", "data_scope", "output_scope", "seller_revision", "design_revision",
    "correction_source", "correction_revision", "revision_ticket"]);

  function editable(name, value) {
    if (serverFields.has(name) || InvoiceItems.fields.includes(name)) return false;
    if (name !== "_auto_ref_number" && !/^[a-z][a-z0-9_]*$/.test(name)) return false;
    if (window.REVISION_TICKET && ["number", "doc_type", "ref_number", "ref_date"].includes(name)) return false;
    if (window.CORRECTION_SOURCE) {
      if (name === "ref_number" || name === "ref_date") return false;
      if (name === "doc_type") return value === "381" || value === "384";
    }
    return true;
  }

  // Older drafts may lack these identifiers. If provided, they must agree
  // with the active editor, even when the storage key itself is correct.
  function matches(values, expected) {
    // As on the server, identical repeated scope values are unambiguous.
    return values === undefined || (values.length > 0 && values.every(value => value === expected));
  }

  function fromForm(data, local) {
    if (!data || typeof data !== "object" || Array.isArray(data)) return null;
    // FormData and the server both store repeated fields as lists of strings.
    // Reject corrupt local records before restoring any individual value.
    if (!Object.values(data).every(column =>
      Array.isArray(column) && column.every(value => typeof value === "string"))) return null;
    if (!matches(data.issuer, window.ISSUER_ID) || !matches(data.data_scope, window.ISSUER_SCOPE)) return null;
    if (local && (!matches(data.correction_source, window.CORRECTION_SOURCE)
      || !matches(data.revision_ticket, window.REVISION_TICKET))) return null;

    const fields = {};
    for (const [name, values] of Object.entries(data)) {
      if (values.length && editable(name, values[0])) fields[name] = values[0];
    }
    for (const name of inactive) {
      const fallback = data["_draft_" + name]?.[0];
      if (!data[name] && fallback !== undefined && editable(name, fallback)) fields[name] = fallback;
    }
    const items = InvoiceItems.fromDraft(data, {isRevision: !!window.REVISION_TICKET});
    // Metadata alone cannot supersede the selected archive. An explicitly
    // cleared field still counts as a value, including an empty string.
    if (local && !items.rows.length && !Object.keys(fields).length) return null;
    if (local && (window.CORRECTION_SOURCE || window.REVISION_TICKET)) {
      // Older forms omitted the selector when only one bank was available.
      // Keep the original bank resolved by the server alongside the saved edits.
      const bank = fields.bank_account ?? window.DRAFT?.invoice?.bank_account;
      fields.bank_account = window.EditorAccounts.fromStoredDraft(bank);
    }
    // A secondary archive may have changed within the same data directory.
    // Preserve the original output scope (even if missing) for the server check.
    fields.output_scope = data.output_scope?.[0] ?? "";
    if (fields.discount_type !== undefined) fields.discount_type = InvoiceItems.discountMode(fields.discount_type);
    return {
      fields, items,
      customerIdentity: data._customer_identity?.[0],
      customerRevision: data._customer_revision?.[0],
      review: {
        designChanged: !!data._review_design,
        designRevision: data.design_revision?.[0],
        correctionRevision: data.correction_revision?.[0],
      },
    };
  }

  function fromArchive({buyer = {}, invoice = {}, items = []}) {
    const keepPeriods = !!(window.CORRECTION_SOURCE || window.REVISION_TICKET);
    // Templates start with the server's new number and dates. Only carry
    // forward fields that also belong to a new invoice.
    const fields = {
      closing_note: invoice.closing_note || "",
      order_reference: invoice.order_reference || "",
      // Older archives used fixed discounts, older form submissions percentages.
      discount_type: InvoiceItems.discountMode(invoice.discount_type, InvoiceCalc.num(invoice.discount) ? "abs" : "pct"),
    };
    for (const name of ["currency", "note", "language", "discount", "discount_reason", "prepaid", "prepaid_ref"]) {
      if (invoice[name] != null && invoice[name] !== "") fields[name] = invoice[name];
    }
    for (const name of ["tax_treatment", "profile", "bank_account"]) {
      if (invoice[name] !== undefined) fields[name] = invoice[name] ?? "";
    }
    if (keepPeriods) {
      fields.due_date = invoice.due_date || "";
      // Only a new correction pins an implicit supply date to the original
      // issue date. Revisions must keep implicit periods implicit.
      const pin = window.CORRECTION_SOURCE && invoice.doc_type !== "386"
        && invoice.prepayment_reference !== true && !items.some(item => item.item_end);
      const fallback = invoice.service_date || (pin ? invoice.issue_date : null);
      const start = invoice.service_start || (!invoice.service_end && fallback);
      const end = invoice.service_end || fallback;
      if (start) fields.service_start = start;
      if (end) fields.service_end = end;
    }
    return {
      fields, items: InvoiceItems.fromArchive(items, {keepPeriods, isRevision: !!window.REVISION_TICKET}), buyer,
      paymentTerm: keepPeriods ? null : buyer.payment_term_days,
    };
  }

  function take(submitted) {
    // Consume a matching handoff even if a POST wins. Do not replay it on
    // reload, or let unavailable storage prevent a failed export returning.
    let local;
    try {
      const raw = window.InvoiceDraft.take(key());
      if (!submitted && raw) local = JSON.parse(raw);
    } catch { /* Missing storage or unreadable local draft. */ }
    const draft = fromForm(submitted ?? local, submitted == null);
    if (draft) return draft;
    return window.DRAFT ? fromArchive(window.DRAFT) : null;
  }

  return {key, save, prepareExport, take};
})();
