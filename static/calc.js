/* Reine Rechenlogik der Live-Vorschau – ohne DOM, damit testbar (Node + Browser).
   MUSS fachlich mit der serverseitigen compute_totals (zugferd.py) übereinstimmen.
   Daher: auf JEDER Stufe runden (wie q() im Server) und Zahlen identisch parsen
   wie normalize_number() in invoice_validation.py. */
(function (root) {
  "use strict";

  // Match Python str.strip() in invoice_validation.py. JS trim() would
  // discard a BOM (U+FEFF) but keep NEXT LINE (U+0085) and U+001C–U+001F.
  const numericSpace = /[\p{White_Space}\u001c-\u001f]/u;
  function trimNumericInput(value) {
    const text = String(value ?? "");
    let start = 0, end = text.length;
    while (start < end && numericSpace.test(text[start])) start++;
    while (end > start && numericSpace.test(text[end - 1])) end--;
    return text.slice(start, end);
  }

  // Match read_invoice_header: check ASCII before uppercasing (e.g. uſd).
  function currencyCode(value = "EUR") {
    const code = trimNumericInput(value);
    return /^[A-Za-z]{3}$/.test(code) ? code.toUpperCase() : null;
  }

  // Zahleneingabe -> normalisierter Dezimaltext. Deutsche Schreibweise: Komma = Dezimaltrenner, Punkte
  // = Tausender. Ohne Komma gilt der Punkt (falls vorhanden) als Dezimaltrenner.
  // MUSS mit normalize_number() übereinstimmen, sonst weichen Vorschau und PDF ab.
  function numericText(v) {
    let s = trimNumericInput(v);
    if (!s) return "0";
    if (s.length > 128) return null;
    if (s.indexOf(",") !== -1) {
      if (!/^[+-]?(?:[0-9]*|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]*(?:[eE][+-]?[0-9]+)?$/.test(s)) return null;
      s = s.replace(/\./g, "").replace(",", ".");
    } else if ((s.match(/\./g) || []).length >= 2) {
      if (!/^[+-]?[0-9]{1,3}(?:\.[0-9]{3})+(?:[eE][+-]?[0-9]+)?$/.test(s)) return null;
      s = s.replace(/\./g, ""); // "1.234.567" = Tausender
    }
    if (!/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/.test(s)) return null;
    return inSupportedRange(s) ? s : null;
  }

  // Compare the original digits like invoice_validation.input_number. Number()
  // would round values just outside [1e-12, 1e12] back onto the boundary.
  function inSupportedRange(text) {
    const [mantissa, exponent = "0"] = text.split(/[eE]/);
    const [whole, fraction = ""] = mantissa.split(".");
    const digits = (whole + fraction).replace(/^[+-]?0*/, "");
    const power = BigInt(exponent) - BigInt(fraction.length);
    if (!digits) {
      // Even zero must have a representable Decimal exponent (MIN_ETINY to MAX_EMAX).
      return power >= -1999999999999999997n && power <= 999999999999999999n;
    }
    const order = power + BigInt(digits.length - 1);
    return order >= -12n && (order < 12n || (order === 12n && /^10*$/.test(digits)));
  }

  function parseNumber(v) {
    const s = numericText(v);
    return s === null ? null : Number(s);
  }

  // Keep the live preview usable while typing; export validates the full input.
  function num(v) { return parseNumber(v) ?? 0; }

  // Zähler und Nenner aus dem Originaltext bilden. Erst nach Multiplikation
  // auf ganze Cent runden, damit auch Werte knapp unter 0,005 korrekt bleiben.
  function decimal(value) {
    const text = numericText(value);
    if (!text || Number(text) === 0) return {n: 0n, d: 1n};
    const [mantissa, exponent = "0"] = text.split(/[eE]/);
    const [whole, fraction = ""] = mantissa.split(".");
    const digits = BigInt(whole + fraction);
    const scale = fraction.length - Number(exponent);
    return scale >= 0 ? {n: digits, d: 10n ** BigInt(scale)}
                      : {n: digits * 10n ** BigInt(-scale), d: 1n};
  }

  function rounded(n, d) {
    if (n < 0n) return -rounded(-n, d);
    return (n + d / 2n) / d; // ROUND_HALF_UP
  }

  function amount(cents) { return Number(cents) / 100; }

  function q(value) {
    const {n, d} = decimal(value);
    return amount(rounded(n * 100n, d));
  }

  function percentage(cents, value) {
    const {n, d} = decimal(value);
    return rounded(cents * n, 100n * d);
  }

  function deduction(cents, value, percent) {
    const {n, d} = decimal(value);
    if (n <= 0n) return 0n;
    const discount = percent ? rounded(cents * n, 100n * d) : rounded(n * 100n, d);
    return discount > cents ? cents : discount;
  }

  function lineCents(qty, price, discVal, discType) {
    const quantity = decimal(qty);
    const unitPrice = decimal(price);
    if (quantity.n <= 0n || unitPrice.n <= 0n) return 0n;
    const gross = rounded(quantity.n * unitPrice.n * 100n, quantity.d * unitPrice.d);
    return gross - deduction(gross, discVal, discType !== "abs");
  }

  function lineNet(qty, price, discVal, discType) {
    return amount(lineCents(qty, price, discVal, discType));
  }

  // Alle Zwischenwerte und Anzeigewerte bleiben ganzzahlige Cent.
  function totalsCents(opts) {
    opts = opts || {};
    const lines = (opts.items || []).map(it => lineCents(it.qty, it.price, it.discVal, it.discType));
    const net = lines.reduce((sum, line) => sum + line, 0n);
    const discount = deduction(net, opts.discount, opts.discountType === "pct");
    const basis = net - discount;
    const tax = percentage(basis, opts.rate);
    const grand = basis + tax;
    const prepaid = deduction(grand, opts.prepaid, false);
    return { lines, net, discount, basis, tax, grand, prepaid, due: grand - prepaid };
  }

  function totals(opts) {
    const { lines, net, discount, basis, tax, grand, prepaid, due } = totalsCents(opts);
    return {
      lines: lines.map(amount), net: amount(net), discount: amount(discount), basis: amount(basis),
      tax: amount(tax), grand: amount(grand), prepaid: amount(prepaid), due: amount(due),
    };
  }

  const api = { trimNumericInput, currencyCode, numericText, parseNumber, num, q, lineNet, totals, totalsCents };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.InvoiceCalc = api;
})(typeof self !== "undefined" ? self : this);
