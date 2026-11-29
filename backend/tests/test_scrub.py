"""Bounded diagnostic filtering without losing structural error information."""

import copy
from http import HTTPStatus
import json
import logging
import random
import re
import string
import time
from urllib.parse import quote
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.core import scrub as scrub_module
from app.core.logging import RequestFormatter
from app.core.scrub import scrub, scrub_text


@pytest.mark.parametrize("text", ["a-" * 32000, "x-" * 32000, "/" + "p" * 20000], ids=["a-hyphens", "x-hyphens", "long-path"])
def test_hostile_text_is_scrubbed_within_two_seconds(text):
    started = time.perf_counter()
    filtered = scrub_text(text)
    elapsed = time.perf_counter() - started
    assert elapsed < 2, f"scrubbing took {elapsed:.3f} s"
    assert filtered.endswith("[truncated]")
    assert len(filtered) <= 8192 + len("[truncated]")


def test_long_access_record_is_formatted_within_two_seconds():
    path = "/" + "a" * 14000
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "GET %s HTTP/1.1" 404', ("127.0.0.1", path), None)
    started = time.perf_counter()
    formatted = RequestFormatter().format(record)
    elapsed = time.perf_counter() - started
    assert elapsed < 2, f"access formatting took {elapsed:.3f} s"
    assert path in formatted
    assert "request_id=" in formatted


def test_overlong_final_exception_line_keeps_its_type_and_masks_its_password():
    error = RuntimeError('password="' + "private-secret-" * 1000 + '"')
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "Failure", (), (type(error), error, None))
    formatted = RequestFormatter().format(record)
    assert "RuntimeError: password=[redacted:password]" in formatted
    assert "private-secret" not in formatted
    assert "[truncated]" in formatted


@pytest.mark.parametrize(("logger", "level"), [("app.test", logging.INFO), ("app.test", logging.WARNING), ("uvicorn.access", logging.INFO), ("uvicorn.access", logging.ERROR)])
def test_only_error_records_outside_access_logs_are_scrubbed(logger, level):
    text = "owner Schmidtke not found alice@example.org"
    record = logging.LogRecord(logger, level, __file__, 1, text, (), None)
    assert text in RequestFormatter().format(record)


def test_postgres_details_are_removed_from_tracker_and_error_logs():
    original = Exception('duplicate key value violates unique constraint "person_name_key" (SQLSTATE 23505)\nDETAIL: Failing row contains (Jürgen, Schmidtke, private-row-value).\nKey (name)=(private-key-value) already exists.\nHINT: private-hint-value\nFailing row contains (private-continuation-value).')
    error = IntegrityError("INSERT INTO person (...) VALUES (...)", {}, original, hide_parameters=True)
    message = str(error)
    event = scrub({"exception": {"values": [{"type": "IntegrityError", "value": message}]}})
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "Database exception", (), (type(error), error, None))
    for result in (json.dumps(event, ensure_ascii=False), RequestFormatter().format(record)):
        for private in ("Jürgen", "Schmidtke", "private-row-value", "private-key-value", "private-hint-value", "private-continuation-value"):
            assert private not in result
        assert "person_name_key" in result
        assert "23505" in result


@pytest.mark.parametrize("name", ["Müller, Jürgen", "MÜLLER, JÜRGEN", "Ludwig van Beethoven", "Max von Muster", "José de García", "José da Silva", "Maria zu Münster", "José García"])
def test_error_context_names_include_accents_particles_and_surname_first(name):
    assert name not in scrub_text("Exception: " + name)


@pytest.mark.parametrize("level", ["info", "warning"])
@pytest.mark.parametrize("prefix", ["", "INFO "])
def test_leveled_breadcrumbs_mask_names_and_preserve_correlation(level, prefix):
    event = {"breadcrumbs": {"values": [{"level": level, "message": prefix + "Suche Mieter Erika Musterfrau", "data": {"request_id": "tracking-123"}}]}}
    breadcrumb = scrub(event)["breadcrumbs"]["values"][0]
    assert "Erika" not in breadcrumb["message"]
    assert "Musterfrau" not in breadcrumb["message"]
    assert "[redacted:name]" in breadcrumb["message"]
    assert breadcrumb["level"] == level
    assert breadcrumb["data"]["request_id"] == "tracking-123"


@pytest.mark.parametrize(("message", "private", "mask"), [
    ("Kontoauszug_DE89370400440532013000.pdf fehlt", "DE89370400440532013000", "iban"),
    ("Kontoauszug_DE89370400440532013000_2026.pdf fehlt", "DE89370400440532013000", "iban"),
    ("1DE89370400440532013000_2026", "DE89370400440532013000", "iban"),
    ("DE89370400440532013000123", "DE89370400440532013000", "iban"),
    ("x" * 80 + "_alice@example.org_2026.pdf", "alice@example.org", "email"),
    ("alice@one.two.three.four.example.org", "alice@one.two.three.four.example.org", "email"),
    ("alice@one.two.three.four.example.org_2026", "alice@one.two.three.four.example.org", "email"),
    ("MÜLLER, hans", "MÜLLER, hans", "name"),
    ("müller, Hans", "müller, Hans", "name"),
])
def test_identifiers_and_mixed_case_names_are_masked_in_events_and_error_logs(message, private, mask):
    error = RuntimeError(message)
    event = scrub({"exception": {"values": [{"type": "RuntimeError", "value": str(error)}]}})
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, (), (type(error), error, None))
    for filtered in (scrub_text(message, error_context=True), json.dumps(event, ensure_ascii=False), RequestFormatter().format(record)):
        assert private not in filtered
        assert f"[redacted:{mask}]" in filtered


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize(("prefix", "private"), [("", "padding"), ("\nDETAIL: ", "private-row-value"), ("password=", "private-password")], ids=["padding", "postgres-detail", "credential"])
def test_long_tracebacks_keep_the_final_exception_line_and_mask_its_name(cached, prefix, private):
    try:
        try:
            raise ValueError(prefix + private * (11000 // len(private) + 1))
        except ValueError as cause:
            raise RuntimeError("owner Schmidtke not found") from cause
    except RuntimeError as error:
        exc_info = (type(error), error, error.__traceback__)
    traceback = logging.Formatter().formatException(exc_info)
    assert len(traceback) > 11000
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "Failure", (), None if cached else exc_info)
    if cached:
        record.exc_text = traceback
    formatted = RequestFormatter().format(record)
    assert formatted.endswith("RuntimeError: owner [redacted:name] not found")
    assert "Schmidtke" not in formatted
    assert private not in formatted
    assert "[truncated]" in formatted
    assert "request_id=" in formatted


@pytest.mark.parametrize("message", ["duplicate Key (owner_name)=(Schmidtke) already exists", "owner Schmidtke not found"])
def test_structured_error_values_are_masked(message):
    assert "Schmidtke" not in scrub_text(message)


@pytest.mark.parametrize("iban", ["DE89-3704-0044-0532-0130-00", "de89 3704 0044 0532 0130 00", "gb82-west-1234-5698-7654-32"])
def test_grouped_and_lowercase_ibans_are_masked(iban):
    assert "[redacted:iban]" in scrub_text(iban)
    assert iban not in scrub_text(iban)


@pytest.mark.parametrize("identity", [
    "ab123456-7890-4abc-8def-123456789abc",
    "12345678-ab12-4abc-8def-123456789abc",
    "12345678-1234-4abc-ab12-123456789abc",
    "12345678-1234-4234-8234-123456789012",
])
@pytest.mark.parametrize("case", [str.lower, str.upper, str.title])
def test_canonical_uuid_identifiers_survive_text_events_and_error_logs(identity, case):
    identity = case(identity)
    message = f"organization {identity} erased"
    assert scrub_text(message) == message
    assert scrub({"exception": {"values": [{"value": message}]}})["exception"]["values"][0]["value"] == message
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, (), None)
    assert message in RequestFormatter().format(record)


def test_generated_uuid_identifiers_remain_complete_in_mixed_text():
    generator = random.Random(196)
    for _ in range(2000):
        identity = str(UUID(int=generator.getrandbits(128), version=4))
        for value in (identity, identity.upper(), identity.title()):
            message = f"organization {value} erased; run_{value}.json; /payments/{value}"
            assert scrub_text(message) == message


@pytest.mark.parametrize("iban", [
    "DE89370400440532013000", "DE89 3704 0044 0532 0130 00", "DE89-3704-0044-0532-0130-00",
    "GB82WEST12345698765432", "GB82 WEST 1234 5698 7654 32", "GB82-WEST-1234-5698-7654-32",
])
@pytest.mark.parametrize("case", [str.lower, str.upper, str.title])
@pytest.mark.parametrize("identity", ["ab123456-7890-4abc-8def-123456789abc", "12345678-1234-4234-8234-123456789012"])
@pytest.mark.parametrize("separator", [" ", "-", "/"])
def test_uuid_spans_do_not_hide_ibans_or_other_secrets(iban, case, identity, separator):
    from app.diagnostics import diagnostic_log_lines

    iban = case(iban)
    message = f"organization {identity}; {iban}{separator}{identity}; {identity}{separator}{iban}; +49 30 12345678; alice@example.org password=private-value"
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, (), (RuntimeError, RuntimeError(message), None))
    record.request_id = identity
    formatted = RequestFormatter().format(record)
    event = {
        "exception": {"values": [{"value": message}]},
        "request": {"url": f"https://example.org/payments/{identity}?iban={quote(iban)}",
                    "headers": {"User-Agent": message, "Authorization": identity}},
        "extra": {"run_id": identity, "payment_id": identity},
    }
    filtered_event = scrub(event)
    for filtered in (scrub_text(message), formatted, json.dumps(filtered_event)):
        assert identity in filtered
        for private in (iban, "+49 30 12345678", "alice@example.org", "private-value"):
            assert private not in filtered
        for mask in ("iban", "phone", "email", "password"):
            assert f"[redacted:{mask}]" in filtered
    assert filtered_event["extra"] == event["extra"]
    assert filtered_event["request"]["url"] == f"https://example.org/payments/{identity}?iban=[redacted:query]"
    assert filtered_event["request"]["headers"] == {"User-Agent": scrub_text(message, error_context=True)}
    assert diagnostic_log_lines(formatted.splitlines()) == [
        f"{formatted[:23]} ERROR request_id={identity} RuntimeError",
    ]


@pytest.mark.parametrize("candidate", ["DE00370400440532013000", "ZZ89370400440532013000", "DE89370400440532013000123"])
def test_invalid_iban_shapes_are_still_conservatively_masked(candidate):
    assert scrub_text(candidate) == "[redacted:iban]"


@pytest.mark.parametrize("identity", ["ab123456-7890-4abc-8def-123456789abc", "12345678-1234-4234-8234-123456789012"])
def test_uuid_valued_credentials_and_queries_remain_redacted(identity):
    assert identity not in scrub_text(f"password={identity} token={identity} https://example.org/?id={identity}")


@pytest.mark.parametrize("template", ["organization {identity}{separator}{phone} erased", "contact {phone}{separator}{identity} erased"])
@pytest.mark.parametrize("separator", [" ", "-", "/", "- ", " - ", "/ ", " / ", ";", ",", ":"])
@pytest.mark.parametrize(("phone", "masked"), [
    ("03012345678", "[redacted:phone]"), ("+49 30 12345678", "[redacted:phone]"),
    ("030/12345678", "[redacted:phone]"), ("(030) 12345678", "[redacted:phone]"),
    ("123 456 7890", "[redacted:phone]"), ("(12345678)", "[redacted:phone])"),
])
@pytest.mark.parametrize("identity", ["12345678-1234-4234-8234-123456789012", "ab123456-7890-4abc-8def-123456789abc"])
def test_uuid_survives_next_to_a_redacted_phone(template, separator, phone, masked, identity):
    message = template.format(identity=identity, separator=separator, phone=phone)
    expected = template.format(identity=identity, separator=separator, phone=masked)
    assert scrub_text(message) == expected
    assert scrub({"exception": {"values": [{"value": message}]}})["exception"]["values"][0]["value"] == expected
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, (), None)
    assert expected in RequestFormatter().format(record)


@pytest.mark.parametrize("text", ["1234567", "123456789012345", "2026-01-01", "created 2026-01-01T12:34:56Z", "INFO Max Mustermann"])
def test_numbers_dates_and_names_outside_error_context_remain_useful(text):
    assert scrub_text(text) == text


@pytest.mark.parametrize("phone", ["+49 30 12345678", "03012345678", "030/12345678", "(030) 12345678", "123 456 7890"])
def test_phone_shapes_are_masked(phone):
    assert phone not in scrub_text(phone)
    assert "[redacted:phone]" in scrub_text(phone)


@pytest.mark.parametrize(("text", "expected"), [
    ("Rückruf an 0151 23456789.", "Rückruf an [redacted:phone]."),
    ("Tel.: 030/1234567.", "Tel.: [redacted:phone]."),
    ("Tel.030 1234567", "Tel.[redacted:phone]"),
    ("IBAN DE89.3704.0044.0532.0130.00", "IBAN [redacted:iban]"),
    ("KontoDE89370400440532013000", "Konto[redacted:iban]"),
    ("tel 0049 30 1234567.", "tel [redacted:phone]."),
])
def test_phone_numbers_and_ibans_beside_punctuation_and_words_are_masked(text, expected):
    assert scrub_text(text) == expected


def test_phone_numbers_are_masked_before_every_kind_of_sentence_punctuation():
    phones = ["+49 30 1234567", "0049 30 1234567", "+49-151-23456789", "030 1234567", "030/1234567", "030-1234567",
              "(030) 1234567", "+49 (0) 30 1234567", "0151 23456789", "0151/23456789", "0301234567"]
    befores = ["Tel ", "Tel.", "Tel.: ", "Rückruf an ", '{"phone": "', "phone=", "Mobil:"]
    afters = ["", ".", ",", ")", ":", ";", "!", "?", "...", '"', '"}', ".\nnächste Zeile", ". Danke", " und Mail"]
    wrong = []
    for phone in phones:
        for before in befores:
            for after in afters:
                text = before + phone + after
                if scrub_text(text) != before + "[redacted:phone]" + after:
                    wrong.append((text, scrub_text(text)))
    assert wrong == []


@pytest.mark.parametrize("text", [
    "Datei 030 1234567.pdf", "Version 10.0123456 ok", "Wert 1.2345678 EUR",
    "Datei 030 1234567.pdf.", "Version 1.2.3.", "Python 3.13.0123456.", "Host 192.168.100.1234567 down",
    "gestartet 12:34:56.0123456", "Dauer 3.0123456 s", "Wert 0.1234567.",
    "Betrag 1.234,56 EUR", "Summe 1.234.567,89.", "Betrag 1234567,89.", "Betrag 12.345.678 EUR",
    "Rechnung RE-2026-0001234.", "Rechnung RE2026-0001234.", "Beleg INV/2026/0042.", "Rechnung Nr-2026-0001234, offen",
    "Stichtag 2026-01-01.", "Stichtag 2026-01-01,", "bis 28.11.2026.", "created 2026-01-01T12:34:56Z.",
    "organization 12345678-1234-4234-8234-123456789012.", "run_ab123456-7890-4abc-8def-123456789abc.json",
])
def test_dates_amounts_versions_files_and_identifiers_beside_punctuation_stay_readable(text):
    assert scrub_text(text) == text


@pytest.mark.parametrize("identity", ["12345678-1234-4234-8234-123456789012", "ab123456-7890-4abc-8def-123456789abc"])
@pytest.mark.parametrize("template", ["organization {identity}; {phone}. erased", "{phone}. organization {identity}", "{phone}.{identity}", "{phone}: {identity}"])
@pytest.mark.parametrize("phone", ["030 1234567", "+49 30 12345678", "0151/23456789"])
def test_phone_numbers_before_a_period_are_masked_next_to_a_uuid(template, phone, identity):
    expected = template.format(identity=identity, phone="[redacted:phone]")
    assert scrub_text(template.format(identity=identity, phone=phone)) == expected


@pytest.mark.parametrize("iban", [
    "DE89.3704.0044.0532.0130.00", "de89.3704.0044.0532.0130.00", "GB82.WEST.1234.5698.7654.32", "gb82.west.1234.5698.7654.32",
    "DE89 3704.0044 0532.0130 00", "DE89-3704.0044-0532.0130-00",
])
@pytest.mark.parametrize(("before", "after"), [
    ("IBAN ", ""), ("iban: ", ""), ("Konto ", "."), ("(", ")"), ("IBAN ", ", Betrag"), ("IBAN ", " invalid"), ("IBAN ", " ungültig"),
    ("IBAN ", ".Danke"), ('{"iban": "', '"}'), ("IBAN=", ";"), ("IBAN ", ".\nnächste Zeile"),
])
def test_ibans_with_dots_between_groups_are_masked_when_the_checksum_holds(iban, before, after):
    assert scrub_text(before + iban + after) == before + "[redacted:iban]" + after


@pytest.mark.parametrize("iban", [
    "DE89370400440532013000", "de89370400440532013000", "DE89 3704 0044 0532 0130 00", "DE89-3704-0044-0532-0130-00",
    "GB82WEST12345698765432", "gb82west12345698765432", "DE89.3704.0044.0532.0130.00", "gb82.west.1234.5698.7654.32",
])
@pytest.mark.parametrize(("before", "after"), [
    ("Konto", ""), ("konto", ""), ("iban", "."), ("Kto:Konto", ")"), ("x", ","), ("a1", ""), ("IBAN", " invalid"),
    ("https://bank.example/konto", ""), ("https://bank.example/iban/Konto", "/details"), ('{"konto": "Konto', '"}'),
])
def test_ibans_glued_to_a_word_are_masked_when_the_checksum_holds(iban, before, after):
    # Letters directly before the country code or a word right behind the last group must not hide the account.
    filtered = scrub_text(before + iban + after)
    assert filtered == before + "[redacted:iban]" + after


def test_two_dotted_ibans_in_one_line_are_both_masked():
    assert scrub_text("von DE89.3704.0044.0532.0130.00 an GB82.WEST.1234.5698.7654.32.") == "von [redacted:iban] an [redacted:iban]."
    assert scrub_text("DE89.3704.0044.0532.0130.00 DE89.3704.0044.0532.0130.00") == "[redacted:iban] [redacted:iban]"
    assert scrub_text("AB12 DE89.3704.0044.0532.0130.00") == "AB12 [redacted:iban]"


@pytest.mark.parametrize("identity", ["12345678-1234-4234-8234-123456789012", "ab123456-7890-4abc-8def-123456789abc"])
@pytest.mark.parametrize("template", [
    "{identity} {iban}", "{iban} {identity}", "{identity}.{iban}.", "{identity}/Konto{iban}", "Konto{iban};{identity}", "{iban}.{identity}",
])
@pytest.mark.parametrize("iban", ["DE89.3704.0044.0532.0130.00", "DE89370400440532013000", "gb82.west.1234.5698.7654.32"])
def test_dotted_and_glued_ibans_next_to_a_uuid_are_masked_and_the_uuid_survives(template, iban, identity):
    message = template.format(identity=identity, iban=iban)
    filtered = scrub_text(message)
    assert identity in filtered
    assert "[redacted:iban]" in filtered
    assert iban.lower() not in filtered.lower()


# One valid IBAN per country of the SWIFT IBAN registry (89 countries, total lengths 15 to 33), built from the
# registry's BBAN structures with the ISO 13616 check digits. They are synthetic, not accounts of anybody.
REGISTRY_IBANS = """
    AD1455142483H2AOKMDJIRY7 AE060419751600421143326 AL1486573123O4F3BHUA686IDQZW
    AT801559630993348391 AZ36NXMZPYZKO08FMW2LPHWY8JKM BA508676505445170034
    BE17010763716149 BG22ZCYC634503YTM1FWJF BH83WOHMOAO66AM6834SUA
    BI5535035828468503294880912 BR1187495897155953543896973D5 BY442YIV0831GS29DBPFL771O7HT
    CH0882377YFTJJSA8LQHU CR66697920844413056114 CY4923879554RWA449O0761RJNBV
    CZ3036723233652725381715 DE85430689891957086386 DJ9705926290920904066350329
    DK4734476082416559 DO29CAI612547866434021983683 EE844005020103276577
    EG890673020132361579937103897 ES4054251105979290247234 FI6413280591530773
    FK05SB073112313246 FO4307653338051916 FR8098903176460II0AWRXDNH90
    GB46XSOW05536623954440 GE61CY7511807741522135 GI82IPPGP9W4HHLTRAL0ZVA
    GL5084768952675897 GR210334810IEVDOMN6ZTR5O8TH GT57X4JE1JT56JKBJG8RCL3A0T42
    HN06ZPZZ56295470910768190775 HR1677693710244864762 HU56653261733076376051100073
    IE74GJTJ83875606389168 IL386892956478759258744 IQ18OQEY710445036634952
    IS140464107022717297021654 IT75O3773654804XE944DBKNJQW JO25WZSU21370LM46FOAUFG4O02OEW
    KW18ZOXOBBZL66IQAG4ASIJF5WCLSN KZ78615HVVXPRO06IS3C LB701990DUNII99G2EMA4HKKWNYH
    LC44UWHLNAFLFU68I9XLJYBXLATJRXUN LI392437810YD8URD7S0C LT086072812257922997
    LU40962JZWJJ5QK7CGV2 LV97MJNYE53U3E3U9JNJ0 LY89607027643374590068137
    MC29486941628848WFJNZYJ0F54 MD59HFU8L0R58P5RPCSJVDJU ME70236773473662052056
    MK82894WX5KDB6QD866 MN798252639024089600 MR7159759218857553300300854
    MT05OFOT71197QZCL7INEJ8I1KAG4ZW MU14AXSX8311471076700157018QUG NI26RDZO97125283837968717264
    NL18KWKG4798674204 NO1897713777999 OM58424YLKEGLCWW32EUGR5
    PK98APEF99T12L5RRSR3B2L4 PL51117239699188080921817602 PS37LQKGS72OLK4Q4J2JK513Q9ZKQ
    PT41310627097342602326883 QA86IHGDBRCLHYL2C8HPKO3OVOUBD RO34TTBF2TIVRFCDUJQIEP4Y
    RS78847285380489166537 RU69056801733406588ZOUGIXUT23IR9M SA4494XFFTWH5A2S4Z5BJYPT
    SC05VCMM32403372843408208145MTD SD2993880047668847 SE3255586387768052701622
    SI28978512042861450 SK1875234002244715958360 SM96X2324803363981SVXBDMBGO
    SO581271891680772921805 ST40807683619327003256859 SV13GDHL89661679106704027255
    TL223033631447975847449 TN6959765284719042288673 TR380676486HS4NS0JMWDXT505
    UA82474617DUUIXMJDH9KEH356I80 VA66667982836427519056 VG02LBGQ0203833706088368
    XK599958510861349741 YE87EAFB2439ZTBP17J17QAGD2QGPJ
""".split()
REGISTRY_LENGTHS = {iban[:2]: len(iban) for iban in REGISTRY_IBANS}


# The reference of the old behaviour: the stages of `scrub_text` that this change touched (IBAN, phone, key-value),
# frozen as main had them before dotted and glued IBANs and punctuated phone numbers were masked. The other stages
# are the module's own, unchanged ones. Whatever the reference replaces, the new `scrub_text` has to replace too:
# masks are only added.
MAIN_IBAN = re.compile(r"(?<![^\W\d_])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}(?![^\W_])", re.I)
MAIN_PHONE_NUMBER = r"(?:\+\d|\(\d|\d)[\d ()/-]{5,62}\d"
MAIN_PHONE_AT_UUID = {
    (left, right): re.compile(
        rf"(?P<prefix>{'^[ ()/-]*?|' if left else ''}(?<![\w.+/-]))"
        rf"(?P<number>{MAIN_PHONE_NUMBER})"
        rf"(?P<suffix>{'[ ()/-]*$|' if right else ''}(?![\w.-]))"
    )
    for left in (False, True)
    for right in (False, True)
}
MAIN_PHONE = MAIN_PHONE_AT_UUID[False, False]
MAIN_KEY_VALUE = re.compile(r"\b(Key[ \t]{1,8}\([^()\r\n]{1,128}\)[ \t]{0,8}=[ \t]{0,8})\([^()\r\n]{0,512}\)")


def main_mask_phone(match):
    number = match["number"]
    if scrub_module._ISO_DATE.fullmatch(number):
        return match[0]
    if number.startswith(("+", "0", "(")) or any(separator in number for separator in " ()/-"):
        return match["prefix"] + "[redacted:phone]" + match["suffix"]
    return match[0]


def main_mask_outside_uuids(value, pattern, replacement):
    parts = []
    start = 0
    for identity in (*scrub_module._UUID.finditer(value), None):
        end = identity.start() if identity is not None else len(value)
        matcher = MAIN_PHONE_AT_UUID[start > 0, identity is not None] if pattern is MAIN_PHONE else pattern
        parts.append(matcher.sub(replacement, value[start:end]))
        if identity is not None:
            parts.append(identity[0])
            start = identity.end()
    return "".join(parts)


def main_scrub_text(value, *, error_context=False):
    truncated = len(value) > scrub_module.MAX_SCRUB_CHARS
    value = value[:scrub_module.MAX_SCRUB_CHARS]
    error_context = error_context or (bool(scrub_module._ERROR_CONTEXT.search(value)) and not scrub_module._INFO_LINE.match(value))
    value = scrub_module._PG_DETAIL.sub("", value)
    value = scrub_module._HEADER.sub(lambda m: f"{m[1]}: [redacted:header]", value)
    value = scrub_module._QUERY.sub(r"\1=[redacted:query]", value)
    value = scrub_module._URI_AUTH.sub(r"\1[redacted:password]@", value)
    value = scrub_module._mask_assignments(value)
    value = scrub_module._BEARER.sub("[redacted:token]", value)
    value = scrub_module._JWT.sub("[redacted:token]", value)
    value = scrub_module._EMAIL.sub("[redacted:email]", value)
    value = main_mask_outside_uuids(value, MAIN_IBAN, "[redacted:iban]")
    value = scrub_module._ADDRESS.sub("[redacted:address]", value)
    value = main_mask_outside_uuids(value, MAIN_PHONE, main_mask_phone)
    value = MAIN_KEY_VALUE.sub(r"\1([redacted:name])", value)
    value = scrub_module._OWNER_NAME.sub(r"\1[redacted:name]\2", value)
    value = scrub_module._mask_names(value, error_context=error_context)
    return value + ("[truncated]" if truncated else "")


def iban_digits(value):
    return "".join(str(int(character, 36)) for character in value)


def iban_with_check_digits(country, bban):
    # ISO 13616: the digits of BBAN + country + check leave remainder 1 modulo 97.
    iban = f"{country}{98 - int(iban_digits(bban + country + '00')) % 97:02d}{bban}"
    assert int(iban_digits(iban[4:] + iban[:4])) % 97 == 1
    return iban


def in_groups(iban, separator):
    return separator.join(iban[start:start + 4] for start in range(0, len(iban), 4))


def readable_groups(iban, filtered):
    return [iban[start:start + 4] for start in range(0, len(iban) - 3, 4) if iban[start:start + 4].lower() in filtered.lower()]


def poisoned_token(generator, lead, iban, separator):
    # A token "CC99" whose own check digits make the text behind it a valid IBAN of CC's registry length that ends
    # inside the real IBAN, at a group boundary when the groups are separated; None when no country length fits.
    gap = sum(character.isalnum() for character in lead)
    fits = [code for code, length in REGISTRY_LENGTHS.items() if gap < length - 4 < gap + len(iban) and (length - 4 - gap) % (4 if separator else 1) == 0]
    if not fits:
        return None
    code = generator.choice(sorted(fits))
    behind = "".join(character for character in lead + iban if character.isalnum())[:REGISTRY_LENGTHS[code] - 4]
    return code + iban_with_check_digits(code, behind)[2:4]


def test_generated_ibans_of_every_registry_length_are_masked_whole_in_every_layout_behind_any_token():
    # Nothing in front of a valid IBAN may end a mask inside it: a unit "WE51", a mandate "MD47", the "DB11" or
    # "DE21" inside a BIC, and a token whose own check digits make a shorter IBAN that ends inside the real one.
    generator = random.Random(924)
    countries = sorted(REGISTRY_LENGTHS)
    plain = ["", "IBAN ", "Konto", "x", "iban:", "https://bank.example/", '{"iban":"', "a1", "(", "Einheit WE51 IBAN ", "BIC DEUTDEDB110 IBAN ", "BIC NOLADE21KIE IBAN "]
    afters = ["", ".", ",", ")", " invalid", " test", ".Danke", "/details", '"}', " ungültig", "\n", ": ok", " abgelehnt"]
    leaks, poisoned = [], 0
    for _ in range(6000):
        country = generator.choice(countries)
        alphabet = "0123456789" if generator.random() < 0.7 else "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        iban = iban_with_check_digits(country, "".join(generator.choice(alphabet) for _ in range(REGISTRY_LENGTHS[country] - 4)))
        separator = generator.choice(["", " ", ".", "-"])
        shown = in_groups(iban, separator)
        lead = generator.choice(plain)
        kind = generator.randrange(3)
        if kind == 1:
            lead = f"{generator.choice(string.ascii_uppercase)}{generator.choice(string.ascii_uppercase)}{generator.randrange(100):02d} " + lead
        elif kind == 2:
            token = poisoned_token(generator, lead if lead.endswith(" ") else lead + " ", shown, separator)
            if token is not None:
                lead = f"{token} " + (lead if lead.endswith(" ") else lead + " ")
                poisoned += 1
        text = lead + (shown.lower() if generator.random() < 0.3 else shown) + generator.choice(afters)
        filtered = scrub_text(text)
        if "[redacted:iban]" not in filtered or readable_groups(iban, filtered):
            leaks.append((text, filtered))
    assert poisoned > 500
    assert leaks == []


@pytest.mark.parametrize("text", [
    "Einheit WE51 IBAN DE89-3704-0044-0532-0130-00 abgelehnt", "Einheit WE51 IBAN DE89 3704 0044 0532 0130 00 abgelehnt",
    "Einheit WE51 IBAN DE89370400440532013000 abgelehnt", "Einheit MD47 IBAN DE89-3704-0044-0532-0130-00 abgelehnt",
])
def test_a_token_before_an_iban_of_the_old_layouts_leaves_the_mask_exactly_as_the_old_pattern_made_it(text):
    assert scrub_text(text) == MAIN_IBAN.sub("[redacted:iban]", text) == "Einheit [redacted:iban] abgelehnt"


@pytest.mark.parametrize(("text", "expected"), [
    ("Einheit WE60 IBAN DE89.3704.0044.0532.0130.00 abgelehnt", "Einheit WE60 IBAN [redacted:iban] abgelehnt"),
    ("Einheit MD47 IBAN DE89.3704.0044.0532.0130.00 abgelehnt", "Einheit MD47 IBAN [redacted:iban] abgelehnt"),
    ("BIC DEUTDEDB110 IBAN GB82.WEST.1234.5698.7654.32.", "BIC DEUTDEDB110 IBAN [redacted:iban]."),
    ("BIC NOLADE21KIE IBAN DE89.3704.0044.0532.0130.00", "BIC NOLADE21KIE IBAN [redacted:iban]"),
])
def test_a_token_before_a_dotted_iban_stays_readable_and_the_iban_is_masked_whole(text, expected):
    assert scrub_text(text) == expected


MASK_TAG = re.compile(r"\[redacted:[a-z]+\]")
PHONE_NUMBERS = ["+49 30 1234567", "0151 23456789", "030/1234567", "(030) 1234567", "0301234567", "030-12345678",
                 "+49-151-23456789", "0049 30 1234567", "123 456 7890", "0151 2345678"]
DATES = ["2026-11-29", "28.11.2026", "2026/11/29", "2026-01-01"]
WORDS = ["Konto", "IBAN", "x", "Einheit", "WE51", "MD47", "BIC", "DE12", "tel", "ab", "Rückruf an", "Datei", "Hauptstraße 12",
         "Musterstr. 5-7", "12345678-1234-4234-8234-123456789012", "ab123456-7890-4abc-8def-123456789abc"]
GLUES = ["-", "/", " ", " - ", ".", "", ";", " (", ") ", "\n", "  ", "/ ", " /"]


def sure_positions(source, output):
    """(the positions of `source` that every reading of `output` has replaced by a tag, the positions that every
    reading keeps), over all ways `output` can be `source` with tags in place of some of its characters; None when
    `output` is no such text."""
    literals = MASK_TAG.split(output)
    length = len(source)
    forward, low = [], 0
    for index, literal in enumerate(literals):
        places = [start for start in range(low, length - len(literal) + 1) if source.startswith(literal, start)]
        if index == 0:
            places = [start for start in places if start == 0]
        if index == len(literals) - 1:
            places = [start for start in places if start + len(literal) == length]
        if not places:
            return None
        forward.append(places)
        low = places[0] + len(literal) + 1
    reachable = forward[-1:]
    for index in range(len(literals) - 2, -1, -1):  # keep the starts that a later literal can still follow
        latest = reachable[0][-1]
        reachable.insert(0, [start for start in forward[index] if start + len(literals[index]) + 1 <= latest])
        assert reachable[0], (source, output)
    kept, replaced = set(), set()
    for index, literal in enumerate(literals):
        kept.update(position for start in reachable[index] for position in range(start, start + len(literal)))
        if index < len(literals) - 1:
            replaced.update(range(reachable[index][0] + len(literal), reachable[index + 1][-1]))
    return set(range(length)) - kept, set(range(length)) - replaced


def generated_iban(generator):
    # A valid registry IBAN in every layout: compact, one separator, a separator per group (mixed) or partial.
    value = generator.choice(REGISTRY_IBANS)
    if generator.random() < 0.15:
        value = value[:generator.randint(4, len(value))]
    layout = generator.randrange(4)
    if layout == 1:
        value = in_groups(value, generator.choice([" ", ".", "-"]))
    elif layout == 2:
        value = "".join(value[start:start + 4] + generator.choice(["", " ", ".", "-"]) for start in range(0, len(value), 4)).rstrip(" .-")
    return value.lower() if generator.random() < 0.15 else value


def generated_text(generator):
    # Valid IBANs of every layout next to the numbers that main masked as a phone shape together with an IBAN
    # tail: phone numbers and dates behind "-", "/", " ".
    def number():
        if generator.random() < 0.15:
            return "".join(generator.choice(string.digits) for _ in range(generator.randint(1, 12)))
        return generator.choice(PHONE_NUMBERS + DATES)

    def piece():
        kind = generator.randrange(5)
        return [lambda: generated_iban(generator), number, lambda: generator.choice(WORDS), lambda: generator.choice(GLUES), lambda: generator.choice(WORDS) + generator.choice(GLUES)][kind]()

    if generator.random() < 0.6:
        lead = generator.choice(["", "", "Konto", "x", "IBAN ", "Einheit WE51 ", "(", "https://bank.example/konto"])
        tail = generator.choice(["", "", ".", ")", " ok", "-", "/"])
        return lead + generated_iban(generator) + generator.choice(GLUES) + number() + generator.choice(GLUES + [""]) + (number() if generator.random() < 0.3 else "") + tail
    return "".join(piece() for _ in range(generator.randint(2, 9)))


def old_behaviour_findings(scrubber, seed, count, make_text=generated_text):
    """Count the generated texts on which main replaced a character that `scrubber` leaves readable."""
    generator = random.Random(seed)
    found = {"violations": [], "masked by main": 0, "masked beyond main": 0}
    for _ in range(count):
        text = make_text(generator)
        old, new = main_scrub_text(text), scrubber(text)
        found["masked by main"] += old != text
        if old == new:
            continue
        before, after = sure_positions(text, old), sure_positions(text, new)
        assert before and after, (text, old, new)  # nothing but tags may differ from the text
        (replaced_before, kept_before), (replaced_after, kept_after) = before, after
        found["masked beyond main"] += bool(replaced_after & kept_before)
        if replaced_before & kept_after:
            found["violations"].append((text, old, new))
    return found


@pytest.mark.parametrize(("text", "on_main", "expected"), [
    ("KontoDE89 3704 0044 0532 0130 00-0151 23456789", "KontoDE89 [redacted:phone]", "Konto[redacted:iban][redacted:phone]"),
    ("KontoDE89 3704 0044 0532 0130 00/030 1234567", "KontoDE89 [redacted:phone]", "Konto[redacted:iban][redacted:phone]"),
    ("DE89.3704 0044 0532 0130 00-0151 23456789", "DE89.3704 [redacted:phone]", "[redacted:iban][redacted:phone]"),
    ("xDE89 3704 0044 0532 0130 00 2026-11-29", "xDE89 [redacted:phone]", "x[redacted:iban][redacted:phone]"),
])
def test_a_phone_number_or_date_behind_a_checked_iban_stays_masked_as_on_main(text, on_main, expected):
    # Main masked the space-grouped tail of such an IBAN and the number behind it as one phone shape.
    assert main_scrub_text(text) == on_main
    assert scrub_text(text) == expected


def test_the_check_of_the_old_behaviour_reads_the_replaced_positions():
    assert sure_positions("a 12 b", "a [redacted:phone] b") == ({2, 3}, {0, 1, 4, 5})
    assert sure_positions("Konto", "Konto") == (set(), set(range(5)))
    assert sure_positions("Konto", "Konto 1") is None  # an output that is no source with tags
    assert sure_positions("ab12 cd34", "[redacted:iban] [redacted:iban]") == ({0, 1, 2, 3, 5, 6, 7, 8}, {4})
    assert sure_positions("x1x1x1x", "x[redacted:iban]x[redacted:iban]x") == ({1, 3, 5}, {0, 6})  # two ways to read it
    # A scrubber that masks nothing is caught on the texts that main masked.
    assert old_behaviour_findings(lambda text: text, 1, 300)["violations"]


def test_every_character_that_main_replaces_is_replaced_on_the_whole_of_scrub_text():
    # The property of the whole function, for texts with IBANs in every layout, phone numbers and dates behind
    # "-", "/" and spaces, UUIDs and addresses: the new head masks a superset of what main's `scrub_text` masked.
    found = old_behaviour_findings(scrub_text, 924, 6000)
    assert found["violations"] == []
    assert found["masked by main"] > 3000
    assert found["masked beyond main"] > 300


@pytest.mark.parametrize("iban", REGISTRY_IBANS)
def test_an_iban_of_every_registry_country_is_masked_whole_dotted_and_glued(iban):
    for text, expected in [
        (f"IBAN {in_groups(iban, '.')} abgelehnt", "IBAN [redacted:iban] abgelehnt"),
        (f"Konto{iban}.", "Konto[redacted:iban]."),
        (f"Kto:{in_groups(iban.lower(), '.')},", "Kto:[redacted:iban],"),
        (f"{in_groups(iban, ' ')};", "[redacted:iban];"),
    ]:
        assert scrub_text(text) == expected


@pytest.mark.parametrize("country", sorted(REGISTRY_LENGTHS))
def test_dotted_or_glued_candidates_of_another_length_than_the_registry_stay_readable(country):
    # A valid checksum alone is no IBAN: the length of the country decides, which keeps host names, file names
    # and module paths readable. Compact, spaced and hyphenated layouts keep the pattern of main, which has no such rule.
    for length in (REGISTRY_LENGTHS[country] - 1, REGISTRY_LENGTHS[country] + 1, REGISTRY_LENGTHS[country] + 3):
        iban = iban_with_check_digits(country, "".join(str((position * 7 + 3) % 10) for position in range(length - 4)))
        for text in (in_groups(iban, "."), "Konto" + iban, "Konto" + in_groups(iban, ".") + "."):
            assert scrub_text(text) == text


@pytest.mark.parametrize("text", [
    "host web31.int.verwalino.net", "web31.int.verwalino.net:8443/health", "backup-db11.eu-central.verwalino.net",
    "host jjg56.staging.backup.backup.net", "Datei reportjs58-2023-draft-invoice.log", "Datei rechnungdr49-report-abrechnung.json",
    "Rechnung EW41.5125.2932.4336.6691", "Rechnung KR25.0334.815.576.198",
    "image registry.example.com/verwalino/example:fa74.0cf50c72.f74b6ac8", "image registry.example.com/verwalino/int:mj97.18246761.db4a4ba0",
    "File app.api.zk99.kontoauszug_statement.run", "File app.core.qy41.kontoauszug_ledger.Job",
])
def test_host_file_invoice_image_and_module_names_with_two_letters_and_two_digits_stay_readable(text):
    # The first version of the checked pass masked about one in a hundred of such names by chance.
    assert scrub_text(text) == text


@pytest.mark.parametrize("lookalike", ["\u017f", "\u212a", "\u0131", "\u0660", "\u0663"], ids=["long-s", "kelvin-sign", "dotless-i", "arabic-zero", "arabic-three"])
def test_case_folding_and_digit_lookalikes_in_an_iban_candidate_never_raise(lookalike):
    for text in (f"DE89.3704.0044.0532.013{lookalike}.00", f"Konto{lookalike}E89370400440532013000", f"{lookalike}E89.3704.0044.0532.0130.00", f"DE{lookalike}9.3704.0044.0532.0130.00"):
        assert isinstance(scrub_text(text), str)


def test_a_long_s_counts_as_an_s_in_every_layout_like_in_the_pattern_of_main():
    # The patterns fold case without re.A, so "ſ" is an "s" for the old pattern and for the checked pass alike.
    assert MAIN_IBAN.sub("[redacted:iban]", "GB82 WEſT 1234 5698 7654 32") == "[redacted:iban]"
    assert scrub_text("GB82 WEſT 1234 5698 7654 32") == "[redacted:iban]"
    assert scrub_text("IBAN GB82.WEſT.1234.5698.7654.32") == "IBAN [redacted:iban]"
    assert scrub_text("KontoGB82WEſT12345698765432") == "Konto[redacted:iban]"


@pytest.mark.parametrize("text", [
    "de12.abcdefghijklmnop", "app.core.scrub.module_x", "DE00.3704.0044.0532.0130.00", "KontoDE00370400440532013000",
    "DE89.3704.0044.0532.0131.00", "ab12.cd34.ef56.gh78.ij90.kl", "release 2026.11.28",
])
def test_dotted_or_glued_candidates_with_a_wrong_checksum_stay_readable(text):
    assert scrub_text(text) == text


def generated_phone_number(generator):
    # A number in a shape that is masked on its own: it starts with "+", "0" or "(" or has a separator in it.
    def separator():
        return generator.choice([" ", " ", "/", "-", ""])

    def digits(low, high, first="0123456789"):
        return generator.choice(first) + "".join(generator.choice(string.digits) for _ in range(generator.randint(low - 1, high - 1)))

    area, subscriber = digits(2, 4, "123456789"), digits(5, 9)
    if generator.random() < 0.15:
        subscriber = subscriber[:3] + " " + subscriber[3:]
    shape = generator.randrange(4)
    if shape == 0:
        return f"0{area}{separator()}{subscriber}"
    if shape == 1:
        return f"(0{area}){separator()}{subscriber}"
    if shape == 2:
        return f"{generator.choice(['+49', '0049', '+43'])}{separator()}{area}{separator()}{subscriber}"
    return f"{generator.choice(['+49', '0049'])}{separator()}(0){area}{separator()}{subscriber}"


LIST_PREFIXES = ["Tel.", "Nr.", "Rückruf an.", ""]
LIST_SEPARATORS = [" ", " ", "/", " / ", " - ", ", ", "; ", " und ", "  "]


def generated_phone_list(generator):
    # Two to seven numbers behind "Tel.", "Nr.", "Rückruf an." or at the start of a line, glued or after a space.
    numbers = [generated_phone_number(generator) for _ in range(generator.randint(2, 7))]
    separators = [generator.choice(LIST_SEPARATORS)] * len(numbers) if generator.random() < 0.6 else [generator.choice(LIST_SEPARATORS) for _ in numbers]
    # A "+" or "(" glued behind "/" starts no number, on main neither (a path, a fraction); it gets a space.
    separators = [" / " if separator == "/" and following[0] in "+(" else separator for separator, following in zip(separators, numbers[1:])]
    prefix = generator.choice(LIST_PREFIXES)
    text = prefix + (generator.choice(["", " "]) if prefix.endswith(".") and generator.random() < 0.3 else "")
    return text + "".join(number + separator for number, separator in zip(numbers, separators + [""]))


@pytest.mark.parametrize(("text", "expected"), [
    ("Tel.0151 23456789 0151 23456789 0151 23456789 0151 23456789 0151 23456789", "Tel.[redacted:phone]"),  # main: "Tel.0151 [redacted:phone]"
    ("Rückruf an.0151 23456789 0151 23456789 0151 23456789 0151 23456789 0151 23456789 0151 23456789", "Rückruf an.[redacted:phone]"),
    ("0151 23456789 0151 23456789 0151 23456789 0151 23456789 0151 23456789", "[redacted:phone]"),  # main: "[redacted:phone] 23456789"
    ("Nr." + " ".join(["030/1234567"] * 40), "Nr.[redacted:phone]"),
    ("Tel. " + " ".join(["(030) 1234567"] * 12) + " erreichbar", "Tel. [redacted:phone] erreichbar"),
    ("Tel.0151 23456789 0151 23456789 0151 23456789 0151 23456789 0151 23456789.", "Tel.[redacted:phone]."),
    # a protected UUID behind the run ends it like a space does
    ("0151 23456789 " * 5 + "-12345678-1234-4234-8234-123456789012", "[redacted:phone] -12345678-1234-4234-8234-123456789012"),  # main: "[redacted:phone] 23456789 -..."
    ("0151 23456789 " * 6 + "0151 23456789-12345678-1234-4234-8234-123456789012", "[redacted:phone]-12345678-1234-4234-8234-123456789012"),
    ("Tel.0151 23456789 " + "0151 23456789 " * 4 + "/ab123456-7890-4abc-8def-123456789abc", "Tel.[redacted:phone] /ab123456-7890-4abc-8def-123456789abc"),
])
def test_a_run_of_phone_characters_is_masked_to_its_end_whatever_its_length(text, expected):
    # The cap of one regex step is 64 characters; where a run is cut, the next piece starts right behind it.
    assert len(text) > 64
    assert scrub_text(text) == expected


def test_no_digit_of_a_listed_phone_number_stays_readable():
    # 2 to 7 numbers in varied shapes behind "Tel.", "Nr.", "Rückruf an." or at a line start.
    generator = random.Random(418)
    texts = [generated_phone_list(generator) for _ in range(4000)]
    assert sum(len(text) > 64 for text in texts) > 1000  # runs that the cap of one step cuts
    assert [text for text in texts if re.search(r"\d", scrub_text(text))] == []


def test_lists_of_phone_numbers_are_never_masked_less_than_on_main():
    # also with a UUID right behind the list, which ends a run like a space
    def list_and_uuid(generator):
        return generated_phone_list(generator) + generator.choice(["", "", "-", "/", " ", " - "]) + generator.choice(["", "12345678-1234-4234-8234-123456789012", "ab123456-7890-4abc-8def-123456789abc"])

    found = old_behaviour_findings(scrub_text, 924, 4000, list_and_uuid)
    assert found["violations"] == []
    assert found["masked by main"] > 3000


KEY_VALUE_PIECES = ["Max Mustermann", "Tel.030 1234567", "030 1234567", "+49 30 1234567", "0151/23456789", "Hauptstraße 12", "abc", "x", "Müller, Jürgen", "ok"]


def generated_key_value_text(generator):
    # "Key (<key>)=(<value>)" with a key near 128 and a value near 512 characters, built from names, phone numbers,
    # IBANs of every layout and the code points that the masks use inside the text; the masks change the length.
    def inner(low, high):
        target, pieces, size = generator.randint(low, high), [], 0
        while size < target:
            kind = generator.random()
            piece = generated_iban(generator) if kind < 0.15 else "\ufdd1" if kind < 0.2 else generator.choice(KEY_VALUE_PIECES)
            pieces.append(piece)
            size += len(piece) + 1
        return " ".join(pieces)[:target]

    # Behind the detail sometimes a run of phone characters with parentheses: a phone mask can take the closing one.
    run = "".join(generator.choice("0123456789 ()/-") for _ in range(generator.randint(20, 90)))
    tail = generator.choice(["", " exists", ".", ".", " " + run, ") " + run, "/" + run])
    return generator.choice(["x ", "duplicate ", "a: "]) + f"Key ({inner(100, 150)})=({inner(470, 560)})" + tail


@pytest.mark.parametrize(("text", "on_main", "expected"), [
    # 508 characters that hold a phone number only the new rule masks: main sees them shorter than the cap.
    ("x Key (id)=(" + ("Max Mustermann Tel.030 1234567 " + "b" * 600)[:508] + ")", "x Key (id)=([redacted:name])", "x Key (id)=([redacted:name])"),
    # a code point of the masks inside the key counts one character, as on main (113 + 1 <= 128, tag 16 would pass 128)
    ("x Key (" + "c" * 113 + "\ufdd1)=(Max Mustermann)", "x Key (" + "c" * 113 + "\ufdd1)=([redacted:name])", "x Key (" + "c" * 113 + "[redacted:phone])=([redacted:name])"),
    # masks that shorten the value: two IBANs of 27 characters give two tags of 15, main sees 506 of 530 characters
    ("x Key (id)=(" + ("Max Mustermann DE89 3704 0044 0532 0130 00 and DE89 3704 0044 0532 0130 00 " + "b" * 600)[:530] + ")", "x Key (id)=([redacted:name])", "x Key (id)=([redacted:name])"),
    # a phone run of 64 characters is one tag of 16: main sees 507 of 555 characters
    ("x Key (id)=(" + "Max Mustermann " + "0151 23456789 " * 4 + "0151 " + "b" * 480 + ")", "x Key (id)=([redacted:name])", "x Key (id)=([redacted:name])"),
    # a phone run that goes on across the closing parenthesis (the run ends further on than main's): the detail stays found
    ("x Key (id)=(Max Mustermann +49 30 1234567) (0049(0)196 8183323 - /6)2)(8/2 159 2((75 /06/674)6(1146))4(963 at", "x Key (id)=([redacted:name])[redacted:phone] at", "x Key (id)=([redacted:name][redacted:phone] at"),
])
def test_the_key_value_rule_masks_the_details_that_main_masks(text, on_main, expected):
    assert main_scrub_text(text) == on_main
    assert scrub_text(text) == expected


@pytest.mark.parametrize(("key", "value", "masked"), [(127, 20, True), (128, 20, True), (129, 20, False), (20, 511, True), (20, 512, True), (20, 513, False)])
def test_the_key_value_caps_are_those_of_main(key, value, masked):
    # No mask in the detail: the text is judged as written, 128 characters for the key and 512 for the value.
    text = "x Key (" + "k" * key + ")=(" + "v" * (value - 14) + "Max Mustermann)"
    assert main_scrub_text(text) == ("x Key (" + "k" * key + ")=([redacted:name])" if masked else text)
    assert scrub_text(text) == main_scrub_text(text)


def test_key_value_details_near_both_caps_keep_every_name_that_main_masks():
    found = old_behaviour_findings(scrub_text, 924, 3000, generated_key_value_text)
    assert found["violations"] == []
    assert found["masked by main"] > 2500


def test_noncharacters_in_the_text_are_masked_never_passed_on():
    # The masks are written as noncharacters while the rules run; a message that carries them itself loses nothing but them.
    filtered = scrub_text("a\ufdd0b\ufdd1c\ufdd2d \ufdd0\ufdd0 \ufdd0\ufdd1")
    assert filtered == "a[redacted:iban]b[redacted:phone]c[redacted:address]d [redacted:iban] [redacted:iban][redacted:phone]"


def test_error_logs_and_tracker_events_mask_punctuated_phones_and_dotted_or_glued_ibans():
    message = "Rückruf an 0151 23456789. IBAN DE89.3704.0044.0532.0130.00 KontoDE89370400440532013000 tel 0049 30 1234567."
    error = RuntimeError(message)
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, message, (), (type(error), error, None))
    event = scrub({"exception": {"values": [{"type": "RuntimeError", "value": message}]}, "breadcrumbs": {"values": [{"message": message}]}})
    for filtered in (RequestFormatter().format(record), json.dumps(event, ensure_ascii=False)):
        for private in ("0151", "23456789", "DE89", "0532", "0049", "1234567"):
            assert private not in filtered
        for mask in ("phone", "iban"):
            assert f"[redacted:{mask}]" in filtered


@pytest.mark.parametrize("unit", [
    "0151 ", "030/", "(0", "+49 ", "1.", "a1.", "0.", "ab12.", "ab12 ", "ab12", "DE89.3704.", "de89 3704.0044 ", "KontoDE89", "9 ", "-0", " (0",
    "DE89.", "DE89 ", "NO93.", "GB82-", "NL91 ", "MD47 ab ", "DE89 3704 0044 0532 0130 0", "IBAN DE89.3704.0044.0532.0130.00 ",
    "KontoDE89 3704 0044 0532 0130 00-0151 23456789 ", "DE89.3704 0044 0532 0130 00/030 1234567 ", "xDE89 3704 0044 0532 0130 00 2026-11-29 ",
    "DE89 3704 0044 0532 0130 00-", "DE89 3704 0044 0532 0130 00 0151 ",
    "Tel.0151 23456789 ", "x Key (", "x Key (c)=(", "x Key (c)=(Tel.030 1234567 ", "x Key (\ufdd1)=(\ufdd1",
])
def test_phone_and_iban_rules_scan_long_repetitions_within_two_seconds(unit):
    text = unit * (20000 // len(unit))
    started = time.perf_counter()
    filtered = scrub_text(text)
    elapsed = time.perf_counter() - started
    assert elapsed < 2, f"scrubbing {unit!r} repeated took {elapsed:.3f} s"
    assert filtered.endswith("[truncated]")


@pytest.mark.parametrize("unit", ["0151 23456789 ", "0 ", "030/1234567/", "(0) ", "+49 30 1234567 ", "0 1 2 3 4 5 6 7 8 9 ", "1-", "0151 23456789-"])
def test_a_run_of_phone_characters_of_8_kib_is_masked_to_its_end_within_two_seconds(unit):
    text = "Tel." + unit * (20000 // len(unit))
    started = time.perf_counter()
    filtered = scrub_text(text)
    elapsed = time.perf_counter() - started
    assert elapsed < 2, f"scrubbing {unit!r} repeated took {elapsed:.3f} s"
    assert filtered.endswith("[truncated]")
    if unit != "1-":  # in "1-1-1-" no digit is followed by anything but a hyphen: no end to cut at, on main neither
        assert not re.search(r"\d", filtered)


@pytest.mark.parametrize("status", list(HTTPStatus))
def test_http_reason_phrases_are_preserved_even_in_exceptions(status):
    assert scrub_text("Exception: " + status.phrase) == "Exception: " + status.phrase


def test_every_diagnostic_container_and_allowed_header_value_is_scrubbed():
    private = "Exception: José García de89 3704 0044 0532 0130 00 alice@example.org"
    event = {
        "tags": {"custom": private}, "extra": {"nested": [private]},
        "contexts": {"custom": {"value": private}},
        "breadcrumbs": {"values": [{"data": {"value": private}}]},
        "request": {"headers": {
            "Content-Type": "application/json", "Content-Length": "12345678", "Accept": "application/json",
            "User-Agent": private, "X-Request-ID": "tracking-123", "X-Person-Name": "Schmidtke",
            "Authorization": "secret-auth", "Cookie": "secret-cookie", "Referer": "private-referrer",
        }},
    }
    before = copy.deepcopy(event)
    filtered = scrub(event)
    assert event == before
    serialized = json.dumps(filtered, ensure_ascii=False)
    for value in ("José García", "de89", "alice@example.org", "Schmidtke", "secret-auth", "secret-cookie", "private-referrer"):
        assert value not in serialized
    headers = filtered["request"]["headers"]
    assert set(headers) == {"Content-Type", "Content-Length", "Accept", "User-Agent", "X-Request-ID"}
    assert headers["Content-Length"] == "12345678"
    assert headers["X-Request-ID"] == "tracking-123"


def test_valid_tracker_identifiers_survive_scrubbing():
    original = {"event_id": "de890044053201300000000000000000", "contexts": {"trace": {"trace_id": "de890044053201300000000000000000", "span_id": "de89004405320130", "parent_span_id": "de89004405320130"}}}
    assert scrub(original) == original


def test_truncated_quoted_secrets_are_masked_before_the_cutoff():
    filtered = scrub_text('password="' + "q" * 20000)
    assert "qqqq" not in filtered
    assert "[redacted:password]" in filtered
    assert filtered.endswith("[truncated]")


@pytest.mark.parametrize("message", ['RuntimeError: password=super-secret-value', 'Exception: password="super-secret-value"', 'Exception: {"detail": "password=super-secret-value"}', 'Exception: error=password=super-secret-value'])
def test_exception_prefixes_and_nested_assignments_cannot_hide_secrets(message):
    error = RuntimeError(message)
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "Failure", (), (type(error), error, None))
    for filtered in (scrub_text(message), RequestFormatter().format(record), json.dumps(scrub({"exception": {"values": [{"value": message}]}}))):
        assert "super-secret-value" not in filtered
        assert "[redacted:password]" in filtered
