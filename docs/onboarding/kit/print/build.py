"""Build the printable welcome kit as PDFs (US Letter).

    python docs/onboarding/kit/print/build.py
    python docs/onboarding/kit/print/build.py --name "Guest" --contact "Sender, phone" --report-by "January 31"

The letter's words come from ../../letter/letter-main.md and the safety box's from the README, so they
are edited there and not here. Anything not given is left as a line to fill in by hand. Output goes in
out/, which git ignores: a finished letter has a guest's name in it. Needs the browser from
requirements-browser.txt (PW_CHANNEL=chrome uses an installed Chrome). Nothing is sent anywhere.
"""
import argparse
import html
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
LETTER = HERE.parents[1] / "letter" / "letter-main.md"
README = HERE.parents[3] / "README.md"
BLANK = '<span class="blank">&nbsp;</span>'
PAGES = {"letter": 1, "quick-start": 2, "probe-tip": 1, "mission-log": 1}


def inline(text: str) -> str:
    """The inline Markdown the letter and the README's safety list use: code, bold, italic."""
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    return re.sub(r"\*([^*]+)\*", r"<i>\1</i>", text)


def markdown(source: str) -> str:
    """Only what those two files use: a heading, rules, lists, paragraphs, and a bold line as a heading."""
    out, items, kind = [], [], None

    def close():
        nonlocal items, kind
        if items:
            out.append(f"<{kind}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{kind}>")
        items, kind = [], None

    for block in re.split(r"\n\s*\n", source.strip()):
        lines = block.splitlines()
        if re.match(r"(-|\d+\.) ", lines[0]):
            for line in lines:
                m = re.match(r"(-|\d+\.) (.*)", line)
                if m:
                    kind = "ul" if m[1] == "-" else "ol"
                    items.append(inline(m[2]))
                else:   # a wrapped line belongs to the item above it
                    items[-1] = items[-1] + " " + inline(line.strip())
            close()
        elif lines[0].startswith("# "):
            out.append(f"<h1>{inline(lines[0][2:])}</h1>")
        elif block.strip() == "---":
            out.append("<hr>")
        elif re.fullmatch(r"\*\*[^*]+\*\*", block.strip()):
            out.append(f"<h2>{inline(block.strip()[2:-2])}</h2>")
        else:
            out.append("<p>" + "<br>".join(inline(line) for line in lines) + "</p>")
    return "\n".join(out)


def safety_list() -> str:
    """The README's safety bullets, whole, with their wrapped lines joined."""
    section = README.read_text(encoding="utf-8").split("## Safety", 1)[1].split("\n## ", 1)[0]
    bullets = re.search(r"(?ms)^- .*?(?=\n\n)", section)
    if not bullets:
        raise SystemExit("README.md: no safety list found under '## Safety'")
    return markdown(re.sub(r"\n  +", " ", bullets[0]))


def documents(a: argparse.Namespace) -> dict[str, str]:
    def given(value):
        return html.escape(value) if value else BLANK

    qr = (HERE / "repo-qr.svg").read_text(encoding="utf-8")
    letter = markdown(LETTER.read_text(encoding="utf-8"))
    for mark, value in {"[Number]": a.number, "[Name]": a.name, "[Contact]": a.contact}.items():
        letter = letter.replace(mark, given(value))
    # Two different dates share one placeholder: the notice's own, and the day to report by.
    letter = letter.replace("Date of notice: [Date]", "Date of notice: " + given(a.date))
    letter = letter.replace("[Date]", given(a.report_by))
    left = re.findall(r"\[[A-Z][a-z]+\]", letter)
    if left:
        raise SystemExit(f"letter-main.md has placeholders this script does not fill: {left}")

    def part(name):
        return (HERE / f"{name}.html").read_text(encoding="utf-8")

    quick = part("quick-start").replace("{{QR}}", qr).replace("{{SAFETY}}", safety_list())
    return {
        "letter": f'<section class="page letter"><div class="qr">{qr}github.com/mshark1/<br>roast-command</div>'
                  f"{letter}</section>",
        "quick-start": quick.replace("{{CONTACT}}", html.escape(a.contact) if a.contact else "whoever sent you this"),
        "probe-tip": '<section class="page cards">' + part("probe-tip") * 10 + "</section>",
        "mission-log": part("mission-log").replace("{{ROWS}}", "<tr><td></td><td></td><td></td><td></td></tr>" * 24),
    }


# Text that runs past its page or card would be cut off without a word, so look for it.
OVERFLOW = """() => [...document.querySelectorAll('.page, .card')].filter(e => {
  const box = e.getBoundingClientRect(), pad = parseFloat(getComputedStyle(e).paddingBottom);
  return e.scrollWidth > e.clientWidth + 1 || [...e.children].some(c => c.getBoundingClientRect().bottom > box.bottom - pad + 1);
}).length"""


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the printable welcome kit.")
    ap.add_argument("--name", help="who the letter is issued to")
    ap.add_argument("--contact", help="who the guest reports to")
    ap.add_argument("--date", help="date of the notice")
    ap.add_argument("--report-by", help="date to report by")
    ap.add_argument("--number", help="order number")
    ap.add_argument("--out", type=Path, default=HERE / "out")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    css = (HERE / "style.css").read_text(encoding="utf-8")
    a.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PW_CHANNEL") or None)
        page = browser.new_page()
        for name, body in documents(a).items():
            page.set_content(f'<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Roast Command: {name}</title>'
                             f"<style>{css}</style><body>{body}</body></html>")
            page.emulate_media(media="print")
            if page.evaluate(OVERFLOW) or page.locator(".page").count() != PAGES[name]:
                raise SystemExit(f"{name}: the text does not fit its page. Shorten it, or adjust style.css.")
            target = a.out / f"{name}.pdf"
            page.pdf(path=str(target), prefer_css_page_size=True, print_background=True)
            print(target)
        browser.close()


if __name__ == "__main__":
    main()
