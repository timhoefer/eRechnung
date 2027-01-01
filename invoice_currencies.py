"""Invoice currencies accepted by the bundled EN 16931 CII validator."""

# BT-5 / BR-CL-04. Keep this in sync with the shipped Schematron, including
# its special codes. Tests compare the lists so the editor need not parse
# the stylesheet or rely on the platform's currency data at startup.
CURRENCY_CODES = tuple("""
    AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BOV BRL BSD
    BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNH CNY COP COU CRC CUP CVE CZK DJF
    DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG
    HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK
    LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN
    NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR
    SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STD SVC SYP SZL THB TJS TMT TND TOP TRY
    TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAF XAG XAU XBA
    XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG
""".split())


def is_currency_code(value: object) -> bool:
    return isinstance(value, str) and value in CURRENCY_CODES


def normalize_currency_code(value: object) -> str | None:
    """Keep legacy lowercase input, but never turn e.g. uſd into USD."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) != 3 or not text.isascii():
        return None
    code = text.upper()
    return code if is_currency_code(code) else None
