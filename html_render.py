"""HTML email templates for Your Job Finder.

The markup mirrors the website's neo-brutalist design system (see
YourJobFinder-Frontend/DESIGN.md): warm off-white surfaces, 2px ink borders,
zero border-radius, hard offset shadows, a single precision-blue accent,
Geist for everything, and the night-navy hero band.

Everything is table-based with inline styles so it renders in Outlook, Gmail,
and friends. No images are used, so blocked-image clients still see the full
layout; the brand mark is a small blue "J" tile built from table cells.
"""
import datetime
import html
import random
import urllib.parse
from typing import Optional

# ── Design tokens, matched to the frontend CSS custom properties ─────────────
BRAND_BLUE = "#006BD2"        # --clr-amber (precision blue)
BRAND_BLUE_DEEP = "#004DA6"   # --clr-amber-d
BRAND_BLUE_LIGHT = "#D6EFFF"  # --clr-amber-l
INK = "#14110F"               # --clr-text
INK_SUB = "#3B3734"           # --clr-sub
INK_FAINT = "#8A8582"         # --clr-faint
SURFACE_BASE = "#FDFBF9"      # --clr-base
SURFACE_RAISED = "#F9F6F3"    # --clr-raised
SURFACE_FLOAT = "#F2F0EC"     # --clr-float
SURFACE_BORDER = "#DBD7D2"    # --clr-border
SURFACE_MUTED = "#BBB6B2"     # --clr-muted
NIGHT = "#101631"             # --clr-night
NIGHT_DEEP = "#06091E"        # --clr-night-deep
NIGHT_LINE = "#374062"        # --clr-night-line
NIGHT_SUB = "#B3B7C5"         # --clr-night-sub
NIGHT_BLUE = "#65A7FA"        # --clr-night-blue
NIGHT_SHADOW = "#515465"      # rgba(233, 230, 222, .3) over NIGHT
SUCCESS = "#007F43"           # --clr-success
DANGER = "#C90019"            # --clr-danger

FONT = "'Geist', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

SITE_URL = "https://yourjobfinder.website"
UNSUBSCRIBE_URL = "https://yourjobfinder.website/unsubscribe/process"

# Terse, anti-noise voice: no exclamation marks, no hype.
greetings = [
    "Today's matches, filtered against your profile.",
    "Fresh listings, run against your profile.",
    "A short list. Only what cleared the bar.",
    "Your alert found these today.",
    "Here's what made the cut.",
]


# ── Small HTML helpers ───────────────────────────────────────────────────────
def _esc(value) -> str:
    """Escape any value for HTML text or a quoted attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def _spacer(height: int) -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="border-collapse:collapse;"><tr>'
        f'<td height="{height}" style="height:{height}px; line-height:{height}px; font-size:0;">&nbsp;</td>'
        f'</tr></table>'
    )


def _rule_row() -> str:
    """Full-width 2px ink divider between stacked panels."""
    return (
        f'<tr><td height="2" bgcolor="{INK}" '
        f'style="height:2px; line-height:2px; font-size:0; background-color:{INK};">&nbsp;</td></tr>'
    )


def _brand_mark(dark: bool = False) -> str:
    """Blue 'J' tile + wordmark, the email-safe version of the site logo."""
    word = "#FFFFFF" if dark else INK
    border = NIGHT_DEEP if dark else INK
    return f'''<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
  <tr>
    <td width="28" height="28" align="center" valign="middle" bgcolor="{BRAND_BLUE}" style="width:28px; height:28px; background-color:{BRAND_BLUE}; border:2px solid {border}; font-family:{FONT}; font-size:15px; line-height:28px; font-weight:700; color:#FFFFFF; text-align:center;">J</td>
    <td style="padding-left:10px; font-family:{FONT}; font-size:11.5px; line-height:1.2; font-weight:700; letter-spacing:0.16em; text-transform:uppercase; color:{word}; white-space:nowrap;">Your Job Finder</td>
  </tr>
</table>'''


def _badge(label: str, *, bg: str = BRAND_BLUE, color: str = "#FFFFFF",
           border: str = INK, align: str = "left") -> str:
    """Zero-radius, 2px-bordered badge (accent fill by default)."""
    return f'''<table role="presentation" align="{align}" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
  <tr>
    <td bgcolor="{bg}" style="background-color:{bg}; border:2px solid {border}; padding:4px 9px; font-family:{FONT}; font-size:10px; line-height:1; font-weight:700; letter-spacing:0.14em; text-transform:uppercase; color:{color}; white-space:nowrap;">{label}</td>
  </tr>
</table>'''


def _button(url: str, label: str, *, bg: str = BRAND_BLUE, color: str = "#FFFFFF",
            border: str = INK, shadow: str = INK, padding: str = "11px 18px",
            font_size: str = "14px") -> str:
    """Flat square button with a hard 4px offset shadow (no blur, no radius)."""
    return f'''<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
  <tr>
    <td bgcolor="{shadow}" style="background-color:{shadow}; padding:0 4px 4px 0;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
        <tr>
          <td bgcolor="{bg}" style="background-color:{bg}; border:2px solid {border}; padding:{padding};">
            <a href="{_esc(url)}" style="display:inline-block; font-family:{FONT}; font-size:{font_size}; line-height:1.1; font-weight:600; letter-spacing:0.01em; color:{color}; text-decoration:none;">{_esc(label)}</a>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>'''


def _head(title: str) -> str:
    return f'''<head>
<meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="color-scheme" content="light" />
<meta name="supported-color-schemes" content="light" />
<title>{_esc(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600;700&amp;family=Geist+Mono:wght@500;700&amp;display=swap" rel="stylesheet" />
<!--[if mso]><style type="text/css">body, table, td, p, h1, h2, h3, a {{ font-family: Arial, Helvetica, sans-serif !important; }}</style><![endif]-->
<style type="text/css">
  body {{ margin:0; padding:0; background-color:{SURFACE_BASE}; -webkit-font-smoothing:antialiased; }}
  a {{ text-decoration:none; }}
  @media only screen and (max-width: 520px) {{
    .sm-px {{ padding-left:20px !important; padding-right:20px !important; }}
    .sm-h1 {{ font-size:28px !important; line-height:1.1 !important; }}
    .sm-stack {{ display:block !important; width:100% !important; padding-left:0 !important; padding-right:0 !important; }}
  }}
</style>
</head>'''


def _framed_card(inner: str, *, bg: str = SURFACE_BASE, width: int = 640) -> str:
    """Outer email shell: 2px ink border plus a 4px hard offset ink shadow."""
    return f'''<table role="presentation" align="center" border="0" cellpadding="0" cellspacing="0" width="{width + 4}" style="width:100%; max-width:{width + 4}px; border-collapse:separate; margin:0 auto;">
  <tr>
    <td bgcolor="{INK}" style="background-color:{INK}; padding:0 4px 4px 0;">
      <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" bgcolor="{bg}" style="width:100%; background-color:{bg}; border:2px solid {INK}; border-collapse:separate;">
        {inner}
      </table>
    </td>
  </tr>
</table>'''


def _document(title: str, card_html: str, preheader: str = "") -> str:
    hidden = ""
    if preheader:
        hidden = (
            f'<div style="display:none; font-size:1px; line-height:1px; max-height:0; max-width:0; '
            f'opacity:0; overflow:hidden; mso-hide:all; color:{SURFACE_BASE};">{_esc(preheader)}</div>'
        )
    return f'''<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
{_head(title)}
<body style="margin:0; padding:0; background-color:{SURFACE_BASE};">
  {hidden}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE_BASE}" style="width:100%; background-color:{SURFACE_BASE}; border-collapse:collapse;">
    <tr>
      <td align="center" style="padding:32px 12px 36px 12px;">
        {card_html}
      </td>
    </tr>
  </table>
</body>
</html>
'''


def _hero_band(*, badge: str, headline: str, subline: str, cta_html: str = "") -> str:
    """Night-stage header: brand lockup, badge, white headline, subcopy, CTA."""
    cta_block = f"{_spacer(24)}{cta_html}" if cta_html else ""
    return f'''<tr>
  <td class="sm-px" bgcolor="{NIGHT}" style="background-color:{NIGHT}; border-bottom:2px solid {INK}; padding:32px 36px 32px 36px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
      <tr>
        <td align="left" valign="middle">{_brand_mark(dark=True)}</td>
        <td align="right" valign="middle">{_badge(badge, bg=BRAND_BLUE, color="#FFFFFF", border=NIGHT_DEEP, align="right")}</td>
      </tr>
    </table>
    <h1 class="sm-h1" style="margin:28px 0 12px 0; font-family:{FONT}; font-size:34px; line-height:1.06; font-weight:700; letter-spacing:-0.02em; color:#FFFFFF;">{headline}</h1>
    <p style="margin:0; font-family:{FONT}; font-size:15px; line-height:1.6; color:{NIGHT_SUB};">{subline}</p>
    {cta_block}
  </td>
</tr>'''


def _field_grid(fields) -> str:
    """Two-column labeled fields, mirroring the site's form field styling."""
    rows = []
    total = len(fields)
    for start in range(0, total, 2):
        pair = fields[start:start + 2]
        last_row = start + 2 >= total
        cells = []
        for i, (label, value) in enumerate(pair):
            bottom = "0" if last_row else "16px"
            padding = f"0 14px {bottom} 0" if i == 0 else f"0 0 {bottom} 14px"
            cells.append(f'''<td width="50%" valign="top" style="width:50%; padding:{padding};">
        <p style="margin:0 0 6px 0; font-family:{FONT}; font-size:10.5px; line-height:1; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:{INK_SUB};">{_esc(label)}</p>
        <p style="margin:0; padding:0 0 8px 0; border-bottom:2px solid {SURFACE_BORDER}; font-family:{FONT}; font-size:14px; line-height:1.45; font-weight:500; color:{INK};">{_esc(value)}</p>
      </td>''')
        if len(cells) == 1:
            cells.append('<td width="50%" style="width:50%;"></td>')
        rows.append(f'<tr>{"".join(cells)}</tr>')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">{"".join(rows)}</table>'


def _bullet_list(items) -> str:
    """Blue-dot list. Items may contain pre-escaped inline HTML."""
    rows = []
    for i, item in enumerate(items):
        pad = "0" if i == len(items) - 1 else "0 0 9px 0"
        rows.append(f'''<tr>
      <td width="16" valign="top" style="width:16px; padding:{pad}; font-family:{FONT}; font-size:14px; line-height:1.5; font-weight:700; color:{BRAND_BLUE};">&bull;</td>
      <td valign="top" style="padding:{pad}; font-family:{FONT}; font-size:13.5px; line-height:1.55; color:{INK_SUB};">{item}</td>
    </tr>''')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">{"".join(rows)}</table>'


def _lead_item(lead: str, text: str) -> str:
    return f'<strong style="color:{INK}; font-weight:600;">{_esc(lead)}</strong> {_esc(text)}'


def _step_cards(steps) -> str:
    """Three 'How it works' cards: blue-light number strip, ink border, hard shadow."""
    cells = []
    for num, title, desc in steps:
        cells.append(f'''<td class="sm-stack" width="33.33%" valign="top" style="width:33.33%; padding:0 5px 12px 5px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
        <tr>
          <td bgcolor="{INK}" style="background-color:{INK}; padding:0 3px 3px 0;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE_BASE}" style="width:100%; background-color:{SURFACE_BASE}; border:2px solid {INK}; border-collapse:separate;">
              <tr>
                <td align="center" valign="middle" height="50" bgcolor="{BRAND_BLUE_LIGHT}" style="height:50px; background-color:{BRAND_BLUE_LIGHT}; border-bottom:2px solid {INK}; font-family:{MONO}; font-size:21px; line-height:50px; font-weight:700; letter-spacing:0.1em; color:{BRAND_BLUE}; text-align:center;">{_esc(num)}</td>
              </tr>
              <tr>
                <td height="85" style="height:85px; padding:12px 12px 14px 12px; vertical-align:top;">
                  <p style="margin:0 0 4px 0; font-family:{FONT}; font-size:14px; line-height:1.25; font-weight:700; letter-spacing:-0.01em; color:{INK};">{_esc(title)}</p>
                  <p style="margin:0; font-family:{FONT}; font-size:12px; line-height:1.5; color:{INK_SUB};">{_esc(desc)}</p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </td>''')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;"><tr>{"".join(cells)}</tr></table>'


def _site_footer(*, links, note: str = "") -> str:
    """Footer modeled on the site footer: wordmark, tagline, nav, copyright."""
    year = datetime.date.today().year
    nav = f'&nbsp;&nbsp;<span style="color:{SURFACE_MUTED};">&middot;</span>&nbsp;&nbsp;'.join(
        f'<a href="{_esc(href)}" style="font-family:{FONT}; font-size:11.5px; font-weight:500; color:{INK_SUB}; text-decoration:underline;">{_esc(label)}</a>'
        for label, href in links
    )
    note_part = f"{note} <span style=\"color:{SURFACE_MUTED};\">&middot;</span> " if note else ""
    return f'''<tr>
  <td class="sm-px" bgcolor="{SURFACE_RAISED}" style="background-color:{SURFACE_RAISED}; border-top:2px solid {INK}; padding:20px 36px 22px 36px;">
    <p style="margin:0 0 2px 0; font-family:{FONT}; font-size:13px; line-height:1.4; font-weight:700; color:{INK};">Your Job Finder</p>
    <p style="margin:0; font-family:{FONT}; font-size:12px; line-height:1.5; color:{INK_SUB};">One email a day, only when something fits.</p>
    <p style="margin:14px 0 0 0; padding:12px 0 0 0; border-top:1px solid {SURFACE_BORDER}; font-family:{FONT}; font-size:11.5px; line-height:1.7; color:{INK_SUB};">{nav}</p>
    <p style="margin:8px 0 0 0; font-family:{FONT}; font-size:11px; line-height:1.5; color:{INK_FAINT};">{note_part}&copy; {year} Your Job Finder</p>
  </td>
</tr>'''


# ── Welcome / confirmation email ─────────────────────────────────────────────
def get_welcome_message(confirm_url):
    """Welcome email: night hero + confirm CTA, then stacked site-style panels."""
    confirm_cta = _button(
        confirm_url,
        "Confirm email \u2197",
        border=NIGHT_DEEP,
        shadow=NIGHT_SHADOW,
        font_size="15px",
    )

    hero = _hero_band(
        badge="Welcome",
        headline="Monitoring started.",
        subline=(
            "We now track sources for the role, type and location you specified. "
            "You'll receive at most one concise email on days a real match appears. "
            "Silence means nothing low quality filled your inbox."
        ),
        cta_html=confirm_cta,
    )

    powers = f'''<tr>
  <td class="sm-px" style="padding:28px 36px 26px 36px;">
    <h2 style="margin:0 0 16px 0; font-family:{FONT}; font-size:20px; line-height:1.2; font-weight:700; letter-spacing:-0.01em; color:{INK};">What powers matching</h2>
    {_field_grid([
        ("Role focus", "Role and related titles"),
        ("Job type", "Your preference"),
        ("Location", "Your preference"),
        ("Filters", "Recency and source quality"),
    ])}
    <p style="margin:14px 0 0 0; font-family:{FONT}; font-size:12px; line-height:1.55; color:{INK_FAINT};">Duplicates, expired and obvious low-quality listings never reach you.</p>
  </td>
</tr>'''

    how = f'''<tr>
  <td class="sm-px" bgcolor="{SURFACE_RAISED}" style="background-color:{SURFACE_RAISED}; padding:28px 31px 18px 31px;">
    <h2 style="margin:0 0 10px 0; font-family:{FONT}; font-size:20px; line-height:1.2; font-weight:700; letter-spacing:-0.01em; color:{INK};">How it works</h2>
    <p style="margin:0 0 18px 0; font-family:{FONT}; font-size:13px; line-height:1.55; color:{INK_SUB};">You set the bar once. Every morning we read the new listings against your profile and send the one that clears it. The rest you never see.</p>
    {_step_cards([
        ("01", "Set your preferences", "Tell us your desired role, skills, location."),
        ("02", "AI finds your matches", "We analyze job postings and compare them to your profile."),
        ("03", "Get your daily email", "Receive jobs daily in your email inbox."),
    ])}
  </td>
</tr>'''

    principles = f'''<tr>
  <td class="sm-px" style="padding:28px 36px 26px 36px;">
    <h2 style="margin:0 0 16px 0; font-family:{FONT}; font-size:20px; line-height:1.2; font-weight:700; letter-spacing:-0.01em; color:{INK};">Principles and what's next</h2>
    {_bullet_list([
        _lead_item("Signal first:", "We prefer silence over irrelevant noise."),
        _lead_item("Semantics:", "Contextual role understanding, not blind keyword tallying."),
        _lead_item("Privacy:", "Data only used to match roles, never sold."),
        _lead_item("Clean delivery:", "No ads. If nothing fits you get no email."),
    ])}
    <p style="margin:14px 0 0 0; font-family:{FONT}; font-size:12px; line-height:1.55; color:{INK_FAINT};">If a strong match appears within ~24h you'll receive your first batch. Quiet means nothing qualified yet.</p>
  </td>
</tr>'''

    control = f'''<tr>
  <td class="sm-px" bgcolor="{SURFACE_RAISED}" style="background-color:{SURFACE_RAISED}; padding:28px 36px 26px 36px;">
    <h2 style="margin:0 0 16px 0; font-family:{FONT}; font-size:20px; line-height:1.2; font-weight:700; letter-spacing:-0.01em; color:{INK};">Your control</h2>
    {_bullet_list([
        _esc("Create another alert later if you need broader or narrower coverage."),
        _esc("One-click unsubscribe link is in every email."),
        _esc("Use the site contact form for support (replies aren't monitored)."),
    ])}
    <p style="margin:14px 0 0 0; font-family:{FONT}; font-size:12px; line-height:1.55; color:{INK_FAINT};">Tip: keep role wording specific for higher precision.</p>
  </td>
</tr>'''

    footer = _site_footer(
        links=[
            ("Terms & Conditions", f"{SITE_URL}/terms"),
            ("Privacy", f"{SITE_URL}/privacy"),
            ("Contact", f"{SITE_URL}/contact"),
        ],
        note="You're receiving this because you created an alert.",
    )

    inner = "\n".join([
        hero,
        _rule_row(),
        powers,
        _rule_row(),
        how,
        _rule_row(),
        principles,
        _rule_row(),
        control,
        footer,
    ])
    return _document(
        "Confirm your email \u00b7 Your Job Finder",
        _framed_card(inner),
        preheader="One click to confirm your alert and start matching.",
    )


# ── Daily matches email ──────────────────────────────────────────────────────
def create_job_card(row, index: Optional[int] = None):
    """Individual job card: numbered, labeled meta fields, blue CTA, hard shadow."""
    title = _esc(getattr(row, "title", None) or "Untitled role")
    company = _esc(getattr(row, "company", None) or "")
    location = _esc(getattr(row, "location", None) or "Not specified")
    job_url = str(getattr(row, "link", "") or "")

    date_posted = getattr(row, "date_posted", None)
    if isinstance(date_posted, datetime.date):
        posted_date = date_posted.strftime("%b %d, %Y")
    else:
        posted_date = "This week"

    number_html = ""
    if isinstance(index, int) and index > 0:
        number_html = (
            f'<p style="margin:0 0 6px 0; font-family:{MONO}; font-size:11px; line-height:1; '
            f'font-weight:700; letter-spacing:0.16em; color:{BRAND_BLUE};">{index:02d}</p>'
        )

    company_html = (
        f'<p style="margin:0 0 14px 0; font-family:{FONT}; font-size:14px; line-height:1.4; '
        f'font-weight:500; color:{INK_SUB};">{company}</p>'
        if company else
        f'<p style="margin:0 0 14px 0; font-size:0; line-height:0;">&nbsp;</p>'
    )

    cta = _button(job_url, "View job \u2197", padding="10px 16px")

    return f'''<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
  <tr>
    <td style="padding:0 0 16px 0;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
        <tr>
          <td bgcolor="{INK}" style="background-color:{INK}; padding:0 4px 4px 0;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE_RAISED}" style="width:100%; background-color:{SURFACE_RAISED}; border:2px solid {INK}; border-collapse:separate;">
              <tr>
                <td style="padding:16px 18px 18px 18px; vertical-align:top;">
                  {number_html}
                  <h3 style="margin:0 0 2px 0; font-family:{FONT}; font-size:18px; line-height:1.3; font-weight:700; letter-spacing:-0.01em; color:{INK};">{title}</h3>
                  {company_html}
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
                    <tr>
                      <td width="56%" valign="top" style="width:56%; padding:0 16px 0 0;">
                        <p style="margin:0 0 5px 0; font-family:{FONT}; font-size:10px; line-height:1; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:{INK_SUB};">Location</p>
                        <p style="margin:0; padding:0 0 8px 0; border-bottom:2px solid {SURFACE_BORDER}; font-family:{FONT}; font-size:13.5px; line-height:1.4; color:{INK};">{location}</p>
                      </td>
                      <td width="44%" valign="top" style="width:44%;">
                        <p style="margin:0 0 5px 0; font-family:{FONT}; font-size:10px; line-height:1; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:{INK_SUB};">Posted</p>
                        <p style="margin:0; padding:0 0 8px 0; border-bottom:2px solid {SURFACE_BORDER}; font-family:{FONT}; font-size:13.5px; line-height:1.4; color:{INK};">{_esc(posted_date)}</p>
                      </td>
                    </tr>
                  </table>
                  {_spacer(16)}
                  {cta}
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>'''


def get_html_template(html_content, email, position, location):
    """Daily matches email containing job cards.

    Args:
        html_content: Concatenated job card HTML blocks.
        email: Recipient email.
        position: Target position string.
        location: Target location string.
    """
    year = datetime.date.today().year
    position_txt = _esc(position or "your role")
    location_txt = _esc(location or "")

    subline = f'Focused roles for <strong style="color:#FFFFFF; font-weight:600;">{position_txt}</strong>'
    if location_txt:
        subline += f' <span style="color:{NIGHT_BLUE};">&middot;</span> {location_txt}'
    else:
        subline += '<span style="color:#FFFFFF;">.</span>'

    hero = _hero_band(
        badge="Daily batch",
        headline="Curated matches",
        subline=subline,
    )

    intro = f'''<tr>
  <td class="sm-px" style="padding:24px 36px 4px 36px;">
    <p style="margin:0; font-family:{FONT}; font-size:15.5px; line-height:1.6; color:{INK_SUB};">{random.choice(greetings)}</p>
  </td>
</tr>'''

    cards = f'''<tr>
  <td class="sm-px" style="padding:18px 36px 2px 36px;">{html_content}</td>
</tr>'''

    tips = f'''<tr>
  <td class="sm-px" style="padding:4px 36px 28px 36px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;">
      <tr>
        <td bgcolor="{INK}" style="background-color:{INK}; padding:0 4px 4px 0;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{BRAND_BLUE_LIGHT}" style="width:100%; background-color:{BRAND_BLUE_LIGHT}; border:2px solid {INK}; border-collapse:separate;">
            <tr>
              <td style="padding:16px 18px 17px 18px;">
                <p style="margin:0 0 6px 0; font-family:{FONT}; font-size:10.5px; line-height:1; font-weight:700; letter-spacing:0.14em; text-transform:uppercase; color:{BRAND_BLUE_DEEP};">Why you got these</p>
                <p style="margin:0; font-family:{FONT}; font-size:12.5px; line-height:1.55; color:{INK_SUB};">Matched on role semantics, location, recency and source quality. Tune further by creating an additional alert with narrower scope.</p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </td>
</tr>'''

    unsub_query = urllib.parse.urlencode({
        "email": email or "",
        "position": position or "",
        "location": location or "",
    })
    footer = _site_footer(
        links=[
            ("Unsubscribe", f"{UNSUBSCRIBE_URL}?{unsub_query}"),
            ("Terms & Conditions", f"{SITE_URL}/terms"),
            ("Privacy", f"{SITE_URL}/privacy"),
            ("Contact", f"{SITE_URL}/contact"),
        ],
        note=f"Sent to {_esc(email or '')}.",
    )

    inner = "\n".join([hero, intro, cards, tips, footer])
    return _document(
        "Your job matches \u00b7 Your Job Finder",
        _framed_card(inner),
        preheader=f"Your matches for {position or 'your alert'}, filtered against your profile.",
    )


# ── Transactional action emails ──────────────────────────────────────────────
def _action_email(pill: str, title: str, body: str, cta_url: Optional[str], cta_label: str) -> str:
    """Single-panel transactional email in the site's panel design language."""
    cta_block = f"{_spacer(24)}{_button(cta_url, cta_label, font_size='15px')}" if cta_url else ""
    note = (
        f'<p style="margin:18px 0 0 0; font-family:{FONT}; font-size:12px; line-height:1.55; '
        f'color:{INK_FAINT};">Didn\'t request this? You can safely ignore the email.</p>'
    )
    inner = f'''<tr>
  <td class="sm-px" style="padding:32px 36px 30px 36px;">
    {_brand_mark(dark=False)}
    {_spacer(24)}
    {_badge(pill, bg=BRAND_BLUE, border=INK, align="left")}
    {_spacer(14)}
    <h1 class="sm-h1" style="margin:0 0 10px 0; font-family:{FONT}; font-size:30px; line-height:1.08; font-weight:700; letter-spacing:-0.02em; color:{INK};">{_esc(title)}</h1>
    <p style="margin:0; font-family:{FONT}; font-size:15px; line-height:1.6; color:{INK_SUB};">{_esc(body)}</p>
    {cta_block}
    {note}
  </td>
</tr>
<tr>
  <td class="sm-px" style="padding:16px 36px 20px 36px; border-top:2px solid {INK};">
    <p style="margin:0; font-family:{FONT}; font-size:11px; line-height:1.55; color:{INK_FAINT};">Your Job Finder <span style="color:{SURFACE_MUTED};">&middot;</span> One email a day, only when something fits. <span style="color:{SURFACE_MUTED};">&middot;</span> <a href="{SITE_URL}" style="color:{INK_SUB}; text-decoration:underline;">yourjobfinder.website</a> <span style="color:{SURFACE_MUTED};">&middot;</span> &copy; {datetime.date.today().year}</p>
  </td>
</tr>'''
    return _document(
        f"{title} \u00b7 Your Job Finder",
        _framed_card(inner, bg=SURFACE_RAISED),
        preheader=body,
    )


def get_login_message(login_url):
    """Magic-link sign-in email: one-time, 30-minute link to the dashboard."""
    return _action_email(
        "Sign in",
        "Your sign-in link",
        "Click below to open your matches dashboard. The link works once and expires in 30 minutes.",
        login_url,
        "Open my dashboard \u2197",
    )


def get_signup_nudge_message():
    """Sent to login attempts from unknown emails: no account leak, just a nudge."""
    return _action_email(
        "Hello",
        "We don't have this email yet",
        "There is no job-alert subscription for this address. Set one up on the site: "
        "tell us your role, job type and location and we scan for matches daily.",
        SITE_URL,
        "Set up job alerts \u2197",
    )
