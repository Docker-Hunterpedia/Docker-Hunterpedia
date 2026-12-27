#!/usr/bin/env python3
"""Build the profile README: SVGs in assets/ and the project block in README.md.

Lists the public, non-fork, non-archived, licensed repositories of GH_USER and
GH_ORGS, then draws one card per repository. All SVG text is converted to paths,
because GitHub images cannot rely on installed fonts.

If the API fails or returns nothing to show, the script exits non-zero before
writing any file. The output depends only on the repository data, so two runs
over the same data produce the same bytes.

Set REPOS_JSON_FILE to a JSON list of GitHub repo objects to build from a
fixture instead of calling the API.
"""
import html
import json
import os
import sys
import urllib.request
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

USER = os.environ.get("GH_USER") or "Docker-Hunterpedia"
ORGS = [o.strip() for o in (os.environ.get("GH_ORGS") or "kast-cms,System-Desgin").split(",") if o.strip()]
ROOT = Path(__file__).resolve().parents[2]
FONTS = Path(__file__).resolve().parent / "fonts"
README = ROOT / "README.md"
ASSETS = ROOT / "assets"
CARDS = ASSETS / "cards"
START = "<!-- PUBLIC-REPOS:START -->"
END = "<!-- PUBLIC-REPOS:END -->"

# Repository names that must never appear, compared in lower case.
EXCLUDE = {
    # Not my project: its README deploys from and credits hieunc229/mailflare
    # (now coworkinc/mailflare). It is a copy, although GitHub does not mark it
    # as a fork.
    "mailflare",
}

# Display name and one short sentence. A repository without an entry uses its
# own name and About text, so new projects show up without a change here.
OVERRIDES = {
    "Docker-Hunterpedia/Helpdock": ("Helpdock", "Customer support: tickets, help center, live chat and grounded AI."),
    "Docker-Hunterpedia/ReverseDock": ("ReverseDock", "A reverse proxy in Rust, built on Cloudflare Pingora."),
    "Docker-Hunterpedia/serverdock": ("ServerDock", "A self-hosted PaaS that runs on a 1 GB VPS."),
    "kast-cms/kast": ("Kast", "A headless CMS with a built-in MCP server and Arabic support."),
    "System-Desgin/AgentDS": ("AgentDS", "Design systems as DESIGN.md files for coding agents."),
    "Docker-Hunterpedia/seo-mcp-server": ("SEO MCP Server", "SEO checks and audits for AI assistants."),
    "Docker-Hunterpedia/StatusDock": ("StatusDock", "A self-hosted status page on Payload and Next.js."),
}

# Design tokens. Black and white only.
BG, INK = "#000000", "#ededed"
MUTED = 0.62
BORDER = 0.08  # white, 1px

# Widths are fixed: two cards and the space between them fit GitHub's profile
# column. Each image keeps GUTTER transparent pixels around its panel.
CARD_W, WIDE_W, CARD_H, GUTTER = 406, 816, 184, 4
MOBILE = "(max-width: 600px)"

HERO_KICKER = "OPEN SOURCE · ALEPPO, SY"
HERO_TITLE = ("Engineering for", "quiet resilience.")
HERO_LEAD = "I build open source tools for servers, support, SEO and AI agents."


def num(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


class Font:
    """Glyph outlines and pair kerning from one TTF."""

    def __init__(self, filename):
        f = TTFont(FONTS / filename)
        self.upm = f["head"].unitsPerEm
        self.cmap = f.getBestCmap()
        self.glyphs = f.getGlyphSet()
        self.hmtx = f["hmtx"]
        self.pairs = []
        if "GPOS" in f:
            gpos = f["GPOS"].table
            wanted = {i for r in gpos.FeatureList.FeatureRecord if r.FeatureTag == "kern"
                      for i in r.Feature.LookupListIndex}
            for i in sorted(wanted):
                for sub in gpos.LookupList.Lookup[i].SubTable:
                    sub = getattr(sub, "ExtSubTable", sub)
                    if sub.LookupType == 2:
                        self.pairs.append(sub)

    def clean(self, text):
        """Drop characters the font cannot draw (emoji and the like)."""
        return " ".join("".join(c for c in text if c.isspace() or ord(c) in self.cmap).split())

    def kern(self, left, right):
        for sub in self.pairs:
            if left not in sub.Coverage.glyphs:
                continue
            if sub.Format == 1:
                for rec in sub.PairSet[sub.Coverage.glyphs.index(left)].PairValueRecord:
                    if rec.SecondGlyph == right:
                        return getattr(rec.Value1, "XAdvance", 0)
            else:
                c1 = sub.ClassDef1.classDefs.get(left, 0)
                c2 = sub.ClassDef2.classDefs.get(right, 0)
                return getattr(sub.Class1Record[c1].Class2Record[c2].Value1, "XAdvance", 0)
        return 0

    def layout(self, text, size, tracking):
        names = [self.cmap[ord(c)] for c in text if ord(c) in self.cmap]
        scale, x, out = size / self.upm, 0.0, []
        for i, name in enumerate(names):
            out.append((name, x))
            x += self.hmtx[name][0] * scale
            if i + 1 < len(names):
                x += self.kern(name, names[i + 1]) * scale + tracking * size
        return out, x

    def width(self, text, size, tracking=0.0):
        return self.layout(text, size, tracking)[1]

    def path(self, text, size, x, y, tracking=0.0, anchor="start", fill=INK, opacity=1):
        glyphs, width = self.layout(text, size, tracking)
        x -= {"start": 0, "middle": width / 2, "end": width}[anchor]
        scale = size / self.upm
        pen = SVGPathPen(self.glyphs, ntos=num)
        for name, gx in glyphs:
            self.glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, x + gx, y)))
        alpha = "" if opacity == 1 else f' fill-opacity="{opacity}"'
        return f'<path fill="{fill}"{alpha} d="{pen.getCommands()}"/>'

    def truncate(self, text, size, max_width, tracking=0.0):
        if self.width(text, size, tracking) <= max_width:
            return text
        while text and self.width(text + "…", size, tracking) > max_width:
            text = text[:-1]
        return text.rstrip(" ,.:;-") + "…"

    def wrap(self, text, size, max_width, max_lines):
        words, lines = text.split(), []
        while words and len(lines) < max_lines:
            line = words.pop(0)
            while words and self.width(f"{line} {words[0]}", size) <= max_width:
                line += " " + words.pop(0)
            if len(lines) == max_lines - 1 and words:
                line = " ".join([line, *words])
                words = []
            lines.append(self.truncate(line, size, max_width))
        return lines


SANS = Font("Geist-Regular.ttf")
HEAD = Font("Geist-Medium.ttf")
MONO = Font("GeistMono-Regular.ttf")


def svg(width, height, label, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(label)}">\n'
            f'<title>{html.escape(label)}</title>\n' + "\n".join(body) + "\n</svg>\n")


def panel(width, height):
    """Black surface with a hairline border and 12px radius."""
    x, w, h = GUTTER, width - 2 * GUTTER, height - 2 * GUTTER
    return (f'<rect x="{x}" y="{x}" width="{w}" height="{h}" rx="12" fill="{BG}"/>\n'
            f'<rect x="{x + .5}" y="{x + .5}" width="{w - 1}" height="{h - 1}" rx="11.5" fill="none" '
            f'stroke="#ffffff" stroke-opacity="{BORDER}"/>')


def mark(cx, top, size):
    """Octagon ring with a square hole, on a 1000 unit box (770 units drawn)."""
    s = size / 770
    return (f'<path transform="translate({num(cx - 500 * s)} {num(top - 115 * s)}) scale({s:.6f})" '
            f'fill="{INK}" fill-rule="evenodd" d="M340 115H660L885 340V660L660 885H340L115 660V340Z'
            f'M333 333V667H667V333Z"/>')


def hero(width):
    wide = width == WIDE_W
    cx = width / 2
    mark_size, title_size, lead_size = (56, 64, 18) if wide else (44, 42, 16)
    top = 52 if wide else 40
    kicker_y = top + mark_size + (44 if wide else 36)
    title_y = kicker_y + (80 if wide else 58)
    line = title_size * 1.02
    lead_y = title_y + line + (56 if wide else 44)
    leads = SANS.wrap(HERO_LEAD, lead_size, width - (96 if wide else 72), 3)
    height = round(lead_y + (len(leads) - 1) * lead_size * 1.5 + (52 if wide else 40))
    inset = f'x="{GUTTER}" y="{GUTTER}" width="{width - 2 * GUTTER}" height="{height - 2 * GUTTER}" rx="12"'
    body = [
        '<defs>'
        '<pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse">'
        f'<circle cx="12" cy="12" r="1" fill="{INK}" fill-opacity="0.16"/></pattern>'
        '<radialGradient id="fade" cx="0.5" cy="0.3" r="0.7">'
        '<stop offset="0.3" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>'
        '</radialGradient>'
        f'<mask id="mask" maskUnits="userSpaceOnUse" x="0" y="0" width="{width}" height="{height}">'
        f'<rect width="{width}" height="{height}" fill="url(#fade)"/></mask>'
        '<radialGradient id="wash" cx="0.5" cy="0" r="0.75">'
        '<stop offset="0" stop-color="#fff" stop-opacity="0.07"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="ink" gradientUnits="userSpaceOnUse" x1="0" y1="{num(title_y + line - title_size * .75)}" '
        f'x2="0" y2="{num(title_y + line + title_size * .25)}">'
        '<stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0.5"/>'
        '</linearGradient></defs>',
        panel(width, height),
        f'<rect {inset} fill="url(#wash)"/>',
        f'<rect {inset} fill="url(#dots)" mask="url(#mask)"/>',
        mark(cx, top, mark_size),
        MONO.path(HERO_KICKER, 12, cx, kicker_y, 0.12, "middle", opacity=MUTED),
        HEAD.path(HERO_TITLE[0], title_size, cx, title_y, -0.035, "middle"),
        HEAD.path(HERO_TITLE[1], title_size, cx, title_y + line, -0.035, "middle", fill="url(#ink)"),
    ]
    body += [SANS.path(t, lead_size, cx, lead_y + i * lead_size * 1.5, anchor="middle", opacity=MUTED)
             for i, t in enumerate(leads)]
    label = f'Open source, Aleppo, SY. {" ".join(HERO_TITLE)} {HERO_LEAD}'
    return svg(width, height, label, body)


def facts(repo):
    stars = repo["stars"]
    return [f for f in (repo["language"], repo["license"]) if f], (
        f"{stars} star{'' if stars == 1 else 's'}" if stars > 0 else "")


def alt_text(repo):
    chips, stars = facts(repo)
    sentence = repo["sentence"].rstrip()
    if sentence and sentence[-1] not in ".!?":
        sentence += "."
    tail = " · ".join(chips + ([stars] if stars else []))
    return " ".join(p for p in (f"{repo['title']}.", sentence, f"{tail}.") if p)


def card(repo, width):
    left = GUTTER + 24
    right = width - GUTTER - 24
    chips, stars = facts(repo)
    body = [panel(width, CARD_H)]
    name_width = right - left
    if stars:
        stars = stars.upper()
        body.append(MONO.path(stars, 11, right, 46, 0.1, "end", opacity=MUTED))
        name_width -= MONO.width(stars, 11, 0.1) + 16
    name = HEAD.truncate(HEAD.clean(repo["title"]), 24, name_width, -0.035)
    body.append(HEAD.path(name, 24, left, 48, -0.035))
    for i, line in enumerate(SANS.wrap(SANS.clean(repo["sentence"]), 16, right - left, 2)):
        body.append(SANS.path(line, 16, left, 84 + i * 24, opacity=MUTED))
    x = left
    for chip in chips:
        label = MONO.truncate(MONO.clean(chip.upper()), 12, right - x - 20, 0.08)
        w = MONO.width(label, 12, 0.08) + 20
        if not label or x + w > right:
            break
        body.append(f'<rect x="{num(x + .5)}" y="134.5" width="{num(w)}" height="25" rx="12.5" fill="none" '
                    f'stroke="#ffffff" stroke-opacity="0.16"/>')
        body.append(MONO.path(label, 12, x + 10.5, 151.5, 0.08, opacity=MUTED))
        x += w + 8
    return svg(width, CARD_H, alt_text(repo), body)


def api_get(url):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-readme-builder",
    })
    if os.environ.get("GITHUB_TOKEN"):
        req.add_header("Authorization", f"Bearer {os.environ['GITHUB_TOKEN']}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def fetch():
    fixture = os.environ.get("REPOS_JSON_FILE")
    if fixture:
        return json.loads(Path(fixture).read_text(encoding="utf-8"))
    repos = []
    for source, kind in [(f"users/{USER}", "owner")] + [(f"orgs/{o}", "public") for o in ORGS]:
        page = 1
        while True:
            batch = api_get(f"https://api.github.com/{source}/repos?type={kind}&per_page=100&page={page}")
            if not isinstance(batch, list):
                raise RuntimeError(f"unexpected API response for {source}")
            repos += batch
            if len(batch) < 100:
                break
            page += 1
    return repos


def select(raw):
    chosen = []
    for r in raw:
        full = r["full_name"]
        spdx = (r.get("license") or {}).get("spdx_id")
        # "private is not False": a record without the flag is not shown.
        if (r.get("private") is not False or r.get("fork") or r.get("archived")
                or spdx in (None, "", "NOASSERTION")
                or full.lower() == f"{USER}/{USER}".lower()
                or r["name"].lower() in EXCLUDE):
            continue
        title, sentence = OVERRIDES.get(full, (r["name"], " ".join((r.get("description") or "").split())))
        chosen.append({
            "full": full, "title": title, "sentence": sentence,
            "language": r.get("language") or "", "license": spdx,
            "stars": int(r.get("stargazers_count") or 0), "pushed": r.get("pushed_at") or "",
        })
    chosen.sort(key=lambda r: r["full"].lower())
    chosen.sort(key=lambda r: (r["stars"], r["pushed"]), reverse=True)
    return chosen


def picture(href, wide, narrow, alt):
    return (f'<a href="{href}"><picture><source media="{MOBILE}" srcset="{narrow}">'
            f'<img src="{wide}" width="{WIDE_W}" alt="{html.escape(alt)}"></picture></a>')


def build(repos):
    """Return every output as {path: text}, without touching the disk."""
    files = {ASSETS / "hero.svg": hero(WIDE_W), ASSETS / "hero-mobile.svg": hero(CARD_W)}
    items = []
    for i, repo in enumerate(repos):
        slug = repo["full"].replace("/", "--")
        narrow = f"assets/cards/{slug}.svg"
        files[ROOT / narrow] = card(repo, CARD_W)
        href = f"https://github.com/{repo['full']}"
        if i == 0 and len(repos) % 2:
            wide = f"assets/cards/{slug}-wide.svg"
            files[ROOT / wide] = card(repo, WIDE_W)
            items.append(picture(href, wide, narrow, alt_text(repo)))
        else:
            items.append(f'<a href="{href}"><img src="{narrow}" width="{CARD_W}" '
                         f'alt="{html.escape(alt_text(repo))}"></a>')

    readme = README.read_text(encoding="utf-8")
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise RuntimeError(f"expected one {START} ... {END} block in README.md")
    head, rest = readme.split(START)
    tail = rest.split(END)[1]
    block = '<p align="center">\n' + "\n".join(items) + "\n</p>"
    files[README] = f"{head}{START}\n\n{block}\n\n{END}{tail}"
    return files


def main():
    try:
        repos = select(fetch())
        if not repos:
            raise RuntimeError("no repositories to show")
        files = build(repos)
    except Exception as error:  # any failure must leave the files as they are
        print(f"ERROR: {error}; nothing changed.", file=sys.stderr)
        return 1

    CARDS.mkdir(parents=True, exist_ok=True)
    for stale in sorted(CARDS.glob("*.svg")):
        if stale not in files:
            stale.unlink()
    for path, text in files.items():
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Built {len(repos)} projects: {', '.join(r['full'] for r in repos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
