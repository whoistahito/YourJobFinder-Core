"""Analytics parsing, normalization and next-path safety helpers."""
import pytest

from backoffice import service


def test_analytics_constants():
    assert service.ANALYTICS_STATES == (
        "all",
        "active",
        "inactive",
        "confirmed",
        "unconfirmed",
    )
    assert service.ANALYTICS_PATH == "/backoffice/analytics"
    assert service.MAX_ANALYTICS_QUERY_LENGTH == 254
    assert service.MAX_ANALYTICS_PAGE == 1_000_000
    assert service.MAX_NEXT_PATH_LENGTH == 2048


# --- safe_analytics_next ---------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "/backoffice/analytics",
        "/backoffice/analytics?q=ali&state=active&page=2",
        "/backoffice/analytics?q=name%40example.com",
        "/backoffice/analytics?q=ali+smith&state=unconfirmed",
        "/backoffice/analytics?state=inactive&page=3",
    ],
)
def test_safe_analytics_next_accepts_valid_relative_paths(value):
    assert service.safe_analytics_next(value) == value


def test_safe_analytics_next_preserves_query_verbatim():
    value = "/backoffice/analytics?q=Ali%20Smith&state=active&page=2"
    assert service.safe_analytics_next(value) == value


def test_safe_analytics_next_length_boundary():
    prefix = "/backoffice/analytics?q="
    max_length = 2048
    exact = prefix + "a" * (max_length - len(prefix))
    over = exact + "a"
    assert len(exact) == max_length
    assert service.safe_analytics_next(exact) == exact
    assert service.safe_analytics_next(over) == service.ANALYTICS_PATH


@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        1.5,
        True,
        b"/backoffice/analytics",
        ["/backoffice/analytics"],
        "",
        " ",
        "backoffice/analytics",
        "?q=x",
        "q=x",
        "?q=x&state=active",
        "https://evil.example/backoffice/analytics",
        "http://localhost/backoffice/analytics",
        "//evil.example/backoffice/analytics",
        "///backoffice/analytics",
        "javascript:alert(1)",
        "data:text/html,hi",
        "/\\evil.example",
        "/backoffice\\analytics",
        "/backoffice/emails",
        "/backoffice/analytics/",
        "/backoffice/analytics/extra",
        "/backoffice/analytics/../emails",
        "/backoffice/analytics/./",
        "/backoffice/analytics#top",
        "/backoffice/analytics?q=x#frag",
        "/backoffice/analytics ",
        " /backoffice/analytics",
        "/backoffice/analytics\n",
        "/backoffice/analytics\r",
        "/backoffice/analytics\t",
        "/backoffice/analytics\x00",
        "/backoffice/analytics\x1f",
        "/backoffice/analytics\x7f",
        "/backoffice/analytics\u00e9",
        "/backoffice/analytics\u2028",
        "/backoffice/analytics?q=caf\u00e9",
        "/backend/analytics",
        "/backoffice/analyticsx",
    ],
)
def test_safe_analytics_next_rejects_unsafe_values(value):
    assert service.safe_analytics_next(value) == "/backoffice/analytics"


def test_safe_analytics_next_uses_custom_default():
    assert (
        service.safe_analytics_next("https://evil.example", default="/custom")
        == "/custom"
    )
    assert service.safe_analytics_next(None, default="/custom") == "/custom"
    assert (
        service.safe_analytics_next("/backoffice/analytics", default="/custom")
        == "/backoffice/analytics"
    )


# --- parse_page ------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1", 1),
        ("2", 2),
        ("001", 1),
        ("00000042", 42),
        ("42", 42),
        (" 7 ", 7),
        ("\t15\n", 15),
        ("1000000", 1_000_000),
    ],
)
def test_parse_page_accepts_positive_ascii_digits(value, expected):
    assert service.parse_page(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        2.5,
        True,
        b"2",
        [],
        "",
        " ",
        "0",
        "00",
        "-1",
        "+2",
        "1.5",
        "1e2",
        "abc",
        "2abc",
        "1 2",
        "1_0",
        "0x10",
        "\u0661",  # Arabic-Indic digit one
        "\uff11",  # fullwidth digit one
        "1000001",
        "9" * 50,
    ],
)
def test_parse_page_rejects_invalid_values(value):
    assert service.parse_page(value) == 1


# --- parse_active_target ---------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("true", True),
        ("TRUE", True),
        (" True ", True),
        ("false", False),
        ("FALSE", False),
        (" false ", False),
    ],
)
def test_parse_active_target_accepts_explicit_booleans(value, expected):
    assert service.parse_active_target(value) is expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        1,
        0,
        b"true",
        [],
        "",
        " ",
        "1",
        "0",
        "on",
        "off",
        "yes",
        "no",
        "flip",
        "toggle",
        "truee",
        "falsey",
    ],
)
def test_parse_active_target_rejects_everything_else(value):
    assert service.parse_active_target(value) is None


# --- normalize_analytics_query ---------------------------------------------


@pytest.mark.parametrize("value", [None, 123, 1.5, b"ali@example.com", []])
def test_normalize_analytics_query_non_string_is_empty(value):
    assert service.normalize_analytics_query(value) == ""


@pytest.mark.parametrize(
    "value,expected",
    [
        ("ali@example.com", "ali@example.com"),
        ("  ali@example.com  ", "ali@example.com"),
        ("   ", ""),
        ("\t\n", ""),
        ("ali\x00@example.com", "ali@example.com"),
        ("a\nb", "ab"),
        ("a\tb", "ab"),
        ("a\rb", "ab"),
        ("a\x7fb", "ab"),
        ("a\u200bb", "ab"),
        ("jos\u00e9@example.com", "jos\u00e9@example.com"),
        ("  a\nb  ", "ab"),
    ],
)
def test_normalize_analytics_query_strips_and_drops_non_printables(value, expected):
    assert service.normalize_analytics_query(value) == expected


def test_normalize_analytics_query_length_caps_after_strip():
    assert service.normalize_analytics_query("a" * 300) == "a" * 254

    long_with_padding = "  " + "a" * 300
    assert service.normalize_analytics_query(long_with_padding) == "a" * 254

    exact = "a" * 254
    assert service.normalize_analytics_query(exact) == exact

    # Slice to 254 then strip again: the trailing space at index 253 is dropped.
    trailing_space = "a" * 253 + " b"
    assert service.normalize_analytics_query(trailing_space) == "a" * 253

    # Non-printable chars are dropped before the length cap is applied.
    noisy = "a\x00" * 200
    assert service.normalize_analytics_query(noisy) == "a" * 200


# --- normalize_analytics_state ---------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["all", "active", "inactive", "confirmed", "unconfirmed"],
)
def test_normalize_analytics_state_accepts_known_states(value):
    assert service.normalize_analytics_state(value) == value


@pytest.mark.parametrize(
    "value,expected",
    [
        (" ACTIVE ", "active"),
        ("Confirmed", "confirmed"),
        ("\tUnConfirmed\n", "unconfirmed"),
        ("ALL", "all"),
    ],
)
def test_normalize_analytics_state_is_case_and_space_insensitive(value, expected):
    assert service.normalize_analytics_state(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        1,
        True,
        b"active",
        [],
        "",
        " ",
        "pending",
        "activee",
        "confirmed,active",
        "activ\u00e9",
    ],
)
def test_normalize_analytics_state_falls_back_to_all(value):
    assert service.normalize_analytics_state(value) == "all"
