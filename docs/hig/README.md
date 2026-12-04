# Apple HIG — extracted reference

Source: `developer.apple.com/design/human-interface-guidelines/`, pulled 2026-12-04.
Raw page text is kept alongside this file (`./*.txt`, ~116 KB) so the claims below can be
checked against the original, not taken on trust.

This file exists to answer one question: **which HIG rules actually apply to a
browser-based desktop control panel, and where does our panel currently diverge?**

The HIG describes native Apple-platform apps. Several of its rules are platform APIs we
cannot use on the web (`NSVisualEffectView`, Dynamic Type, SF Symbols). Those are marked
below as *not applicable* rather than quietly ignored, so the list stays honest.

---

## 1. The macOS type scale (the one that matters here)

This is the panel's platform of record: a desktop app at ~1440 wide. The macOS table,
verbatim from `typography.txt`:

| Style | Weight | Size (pt) | Line height (pt) |
|---|---|---|---|
| Large Title | Regular | 26 | 32 |
| Title 1 | Regular | 22 | 26 |
| Title 2 | Regular | 17 | 22 |
| Title 3 | Regular | 15 | 20 |
| Headline | Bold | 13 | 16 |
| Body | Regular | 13 | 16 |
| Callout | Regular | 12 | 15 |
| Subheadline | Regular | 11 | 14 |
| Footnote | Regular | 10 | 13 |
| Caption 1/2 | Regular / Medium | 10 | 13 |

Two structural facts fall out of this table, and they are the most useful things in the
whole HIG for a dense dashboard:

1. **The macOS body size is 13, not 16.** A native Mac utility reads smaller than the
   16px web default. A dense desktop panel at 13–14px is *correct*, not cramped.
2. **Line heights are tight.** Body 13/16 is a ratio of **1.23**. Title 3 15/20 is **1.33**.
   The HIG does not use the generous 1.5–1.6 a marketing page uses. Dense information
   wants tight leading; loose leading is for long passages, and the guidance says so:
   loose for wide columns, tight for list rows, and never tight for three or more lines.

Minimum sizes: macOS **10 pt** floor, default 13 pt. Anything under 10 is a defect.

Also stated: avoid light weights (prefer Regular / Medium / Semibold / Bold), minimise the
number of typefaces, and build hierarchy from **weight and size together**, not size alone.

Tracking: the system font adjusts tracking per point size, so a mockup must too —
negative on large text, near zero on body, slightly positive on small text. (Matches
§15 of the `apple-design` skill.)

### Where our panel diverges

| Element | Panel | HIG neighbour | Verdict |
|---|---|---|---|
| Body / nav | 14 / 20 (1.43) | Title 3 15 / 20, Body 13 / 16 (1.23) | **looser than HIG** |
| Card title | 13 / 20 (1.54) | Headline 13 / 16 (1.23) | **looser than HIG** |
| Meta / labels | 12 / 16 (1.33) | Callout 12 / 15 (1.25) | close |
| Scale labels | 11 / 14 (1.27) | Subheadline 11 / 14 (1.25) | matches |
| Stat figure | 28 / 28 (1.0) | Large Title 26 / 32 (1.23) | **display-tight, acceptable** for a single-line numeral |

The pattern: our small text already matches, and our paragraphs are deliberately looser
because web body copy is read in longer runs than a native list row. The one real
divergence worth fixing if we want a Mac feel is the **card title at 13/20** — HIG's
Headline is 13/**16**. Tightening it would make the whole panel read denser and more
instrument-like.

---

## 2. Layout

Verbatim, the parts that bind:

- **Visual hierarchy:** order by importance; people read top→bottom, leading→trailing, so
  the most important items go near the top and leading edge. Align elements so they can
  be scanned; use indentation to convey subordination. *Aligned items are assumed
  related; indented items are assumed subordinate* — so alignment is a semantic
  statement, not decoration.
- **Size classes:** every dimension is `compact` or `regular`, and you must consider all
  four combinations. A layout that only works at one width is unfinished.
- **Guides and safe areas:** a safe area is what isn't covered by chrome. Inset primary
  content from the edges.
- **Consistent spacing:** "When content isn't consistently spaced, it no longer looks
  like a grid and it's harder for people to scan."

Applied to the panel: the 4px grid and the sidebar/content split already satisfy the
alignment rule. The size-class rule is why the layout has 1100px and 760px breakpoints
rather than one responsive fallback.

*Not applicable:* UIKit collection-view column maths, safe-area inset values in points
(60/80) which are device-specific.

---

## 3. Sidebars

- A sidebar appears on the **leading side** and navigates between areas.
- It "requires a large amount of vertical and horizontal space" — when space is limited a
  more compact control (tab bar) is the better answer.
- On macOS, **row height, text and glyph size scale together** as small / medium / large,
  and the person can change it in System Settings.
- Consider **auto-hiding the sidebar when the container resizes** (Mail collapses its
  sidebar rather than squeezing content).

Applied: our sidebar is on the leading side with rows that keep a constant height (34px)
and an icon column — consistent with the rule that row height and glyph size move
together. What we don't do: offer a size setting, and auto-collapse on resize (we switch
to a horizontal bar at 760px, which is the tab-bar answer the HIG points to).

---

## 4. Color

- Don't use the same colour for different meanings. Especially: don't style
  non-interactive text with the colour that signals "this is a button".
- Colours must hold up in **light, dark, and increased contrast**.
- With Increase Contrast on, differences become far more apparent — so a palette that
  only just passes contrast is not really passing.

Applied: one accent (brass) reserved for the one thing that matters per screen, semantic
green/red only on status, text in three roles from a single ramp. Every pair we ship is
measured: muted 4.79:1, accent 7.29:1 on the card.

*Not applicable:* system colours (`labelColor`, `systemBlue`) that adapt automatically.

---

## 5. Dark Mode

- **Don't offer an app-specific appearance switch.** It creates more work and makes people
  think the app is broken when it ignores the system setting.
- Ensure the app looks good in **both** modes and under **Auto**, which can switch while
  the app is running.
- Test legibility with Increase Contrast **and** Reduce Transparency, separately and
  together.

Applied: the panel is dark-only, which is the one place we knowingly break this rule —
it is a local admin tool with no light variant yet. If it grows a light mode it must
follow the system (`prefers-color-scheme`), not a custom toggle. Worth noting as a real
gap rather than pretending it's covered.

---

## 6. Materials

Two material types: **Liquid Glass** (a functional layer floating above content —
toolbars, sidebars, tab bars) and **standard materials** (differentiation *within* the
content layer). The HIG's stated purpose for materials is hierarchy: letting colour pass
through so foreground separates from background.

Applied: sidebar and page header are opaque surface steps rather than translucent glass.
On the web, `backdrop-filter` costs a compositing layer and hurts text legibility over
dense numerals. The hierarchy the material would create is already carried by surface
steps plus hairlines, so the blur would be decoration. This is a deliberate divergence.

---

## 7. Motion (from `motion.txt`)

- Motion should be **purposeful** and **optional** — never the only way to understand a
  change.
- Avoid gratuitous animation; people who set Reduce Motion must still get complete
  feedback.

Applied: transitions are limited to colour, border and transform at 120–180ms; one 320ms
entrance with a 40ms stagger; duration values only. `prefers-reduced-motion` is honoured
by the entrance animation.

*Gap:* the entrance animation does not yet check `prefers-reduced-motion`. Fix: a media
query that drops `rise` to a plain opacity change.

---

## 8. Accessibility

- Minimum macOS text 10 pt; default 13 pt.
- Support Increase Contrast and Reduce Transparency.
- Don't ship an appearance toggle that overrides the system.

Applied: text floor is 11px (above the 10pt floor), focus rings are visible on every
interactive element (`:focus-visible`, 2px accent), the switch is a real `role="switch"`
with keyboard handling, and tables use `th` with `class="num"` for numeric alignment.

*Gaps worth closing:* no `prefers-reduced-motion` handling; no `prefers-contrast: more`
variant; the toggle's on/off state is announced but the ledger bars have no text
alternative (they duplicate a number that is already present, so this is minor).

---

## What to actually change, ranked

1. **Card titles 13/20 → 13/16** (HIG Headline). Densest single win, makes the panel read
   like a Mac utility instead of a web page.
2. **Honour `prefers-reduced-motion`** on the entrance — one media query.
3. **Add `prefers-contrast: more`** — raise hairline opacity and text roles.
4. Consider **body 14/20 → 13/18**: closer to HIG Body, buys vertical space in tables.
5. Leave the sidebar opaque and the dark-only palette alone, and say why (documented
   above) rather than half-following the HIG.

The rest of the panel already sits on the right side of the guidance: 4px grid, one
accent used rarely, hairlines instead of glows, tabs-free leading-side navigation,
numbers in tabular mono with one format.
