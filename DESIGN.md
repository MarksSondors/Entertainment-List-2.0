---
version: alpha
name: Entertainment List
description: A Windows 98 desktop for a small group of friends' watch lists. Bevelled grey windows, navy title bars and one pixel font. Dark mode is the same machine at night, not a different product.
colors:
  primary: "#000080"
  title-end: "#1084d0"
  on-primary: "#ffffff"
  desktop: "#008080"
  face: "#c0c0c0"
  face-light: "#dfdfdf"
  highlight: "#ffffff"
  shadow: "#808080"
  edge: "#0a0a0a"
  text: "#000000"
  text-muted: "#4a4a4a"
  input-bg: "#ffffff"
  link: "#0000a0"
  error: "#990000"
  success: "#0d5c0d"
  focus: "#000080"
  well-text: "#000000"
  disabled-text: "#808080"
  card-hi: "#ffffff"
  card-lo: "#6c6c6c"
  selection: "#000080"
  accent-text: "#005555"
  rating-good: "#1e6b2e"
  rating-mid: "#7a5d00"
  rating-bad: "#9c1f1b"
  avg-rating: "#ffc107"
  danger-fill: "#a80000"
  success-fill: "#1e6b2e"
  on-danger-text: "#ffffff"
  primary-dark: "#000040"
  title-end-dark: "#0a5f9e"
  desktop-dark: "#01090c"
  face-dark: "#303030"
  face-light-dark: "#3f3f3f"
  highlight-dark: "#5c5c5c"
  shadow-dark: "#141414"
  edge-dark: "#000000"
  text-dark: "#eaeaea"
  text-muted-dark: "#b4b4b4"
  input-bg-dark: "#1b1b1b"
  link-dark: "#9cc4ff"
  error-dark: "#ff8a8a"
  success-dark: "#5fd35f"
  focus-dark: "#9cc4ff"
  well-text-dark: "#f2f2f2"
  disabled-text-dark: "#7a7a7a"
  card-hi-dark: "#848484"
  card-lo-dark: "#000000"
  selection-dark: "#0a5f9e"
  accent-text-dark: "#5fd3d3"
  on-danger-text-dark: "#2b0000"
typography:
  title-bar:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 12px
    fontWeight: 700
    lineHeight: 1.2
  heading:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 18px
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.45
  caption:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 11px
    fontWeight: 400
    lineHeight: 1.4
  button-primary:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 14px
    fontWeight: 700
    lineHeight: 1
  input-touch:
    fontFamily: Pixelated MS Sans Serif
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.2
rounded:
  none: 0px
spacing:
  hair: 2px
  xs: 4px
  sm: 6px
  md: 8px
  lg: 12px
  xl: 16px
  xxl: 20px
components:
  window:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    rounded: "{rounded.none}"
    padding: 3px
  title-bar:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.title-bar}"
    height: 24px
  button:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    height: 40px
  button-hover:
    backgroundColor: "{colors.face-light}"
    textColor: "{colors.text}"
  button-primary:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    typography: "{typography.button-primary}"
    height: 44px
  field-input:
    backgroundColor: "{colors.input-bg}"
    textColor: "{colors.well-text}"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    height: 40px
  caption:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text-muted}"
    typography: "{typography.caption}"
  link:
    backgroundColor: "{colors.face}"
    textColor: "{colors.link}"
  link-hover:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
  field-error:
    backgroundColor: "{colors.face}"
    textColor: "{colors.error}"
    typography: "{typography.caption}"
  status-ok:
    backgroundColor: "{colors.face}"
    textColor: "{colors.success}"
  alert:
    backgroundColor: "{colors.face-light}"
    textColor: "{colors.text}"
    padding: 10px
  status-bar-field:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    typography: "{typography.caption}"
  focus-ring:
    backgroundColor: "{colors.face}"
    textColor: "{colors.focus}"
  bevel-highlight:
    backgroundColor: "{colors.highlight}"
  bevel-shadow:
    backgroundColor: "{colors.shadow}"
  bevel-edge:
    backgroundColor: "{colors.edge}"
  desktop:
    backgroundColor: "{colors.desktop}"
  title-bar-end:
    backgroundColor: "{colors.title-end}"
  dialog:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    width: 560px
  dialog-button:
    backgroundColor: "{colors.face}"
    textColor: "{colors.text}"
    typography: "{typography.label}"
    height: 32px
  selection:
    backgroundColor: "{colors.selection}"
    textColor: "{colors.on-primary}"
  accent-text:
    backgroundColor: "{colors.face}"
    textColor: "{colors.accent-text}"
  rating-good:
    backgroundColor: "{colors.rating-good}"
    textColor: "{colors.on-primary}"
  rating-mid:
    backgroundColor: "{colors.rating-mid}"
    textColor: "{colors.on-primary}"
  rating-bad:
    backgroundColor: "{colors.rating-bad}"
    textColor: "{colors.on-primary}"
  avg-rating:
    backgroundColor: "{colors.avg-rating}"
    textColor: "{colors.text}"
  button-danger:
    backgroundColor: "{colors.danger-fill}"
    textColor: "{colors.on-primary}"
  button-add:
    backgroundColor: "{colors.success-fill}"
    textColor: "{colors.on-primary}"
  alert-icon:
    backgroundColor: "{colors.error}"
    textColor: "{colors.on-danger-text}"
  card-edge-hi:
    backgroundColor: "{colors.card-hi}"
  card-edge-lo:
    backgroundColor: "{colors.card-lo}"
  disabled-text:
    backgroundColor: "{colors.disabled-text}"
  window-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.text-dark}"
    rounded: "{rounded.none}"
    padding: 3px
  title-bar-dark:
    backgroundColor: "{colors.primary-dark}"
    textColor: "{colors.on-primary}"
    typography: "{typography.title-bar}"
    height: 24px
  title-bar-end-dark:
    backgroundColor: "{colors.title-end-dark}"
  button-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.text-dark}"
    typography: "{typography.body}"
    height: 40px
  button-hover-dark:
    backgroundColor: "{colors.face-light-dark}"
    textColor: "{colors.text-dark}"
  field-input-dark:
    backgroundColor: "{colors.input-bg-dark}"
    textColor: "{colors.well-text-dark}"
    typography: "{typography.body}"
    height: 40px
  caption-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.text-muted-dark}"
    typography: "{typography.caption}"
  caption-on-light-face-dark:
    backgroundColor: "{colors.face-light-dark}"
    textColor: "{colors.text-muted-dark}"
    typography: "{typography.caption}"
  link-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.link-dark}"
  field-error-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.error-dark}"
    typography: "{typography.caption}"
  status-ok-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.success-dark}"
  focus-ring-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.focus-dark}"
  bevel-highlight-dark:
    backgroundColor: "{colors.highlight-dark}"
  bevel-shadow-dark:
    backgroundColor: "{colors.shadow-dark}"
  bevel-edge-dark:
    backgroundColor: "{colors.edge-dark}"
  desktop-dark:
    backgroundColor: "{colors.desktop-dark}"
  selection-dark:
    backgroundColor: "{colors.selection-dark}"
    textColor: "{colors.on-primary}"
  accent-text-dark:
    backgroundColor: "{colors.face-dark}"
    textColor: "{colors.accent-text-dark}"
  alert-icon-dark:
    backgroundColor: "{colors.error-dark}"
    textColor: "{colors.on-danger-text-dark}"
  card-edge-hi-dark:
    backgroundColor: "{colors.card-hi-dark}"
  card-edge-lo-dark:
    backgroundColor: "{colors.card-lo-dark}"
  disabled-text-dark:
    backgroundColor: "{colors.disabled-text-dark}"
---

## Overview

The site is a Windows 98 desktop: every screen is a window with bevels and a navy title bar,
sitting on a wallpaper. The retro look is the point, so it is applied seriously: one pixel font,
square corners, light-from-top-left bevels, and no gradients except the title bar's.

**The sign-in page is the reference implementation.** It is the most recent and most carefully
built screen (`static/css/el/*.css` + `main.css` + `login.css`, no inline CSS, no third-party
requests). It passes every contrast check in both themes, and its touch targets are 48–54 px on
phones. Every other page should converge on it. Where an inner page and the sign-in page
disagree, the sign-in page is right unless this file says otherwise.

The theme follows the device (`prefers-color-scheme`). There is no toggle. Dark mode keeps the
same structure and only swaps the palette. Title bars stay navy, just darker.

`static/css/el/tokens.css` holds the tokens in code, for every page. The YAML above is the same palette, with dark values as
`*-dark` keys. When the two disagree, fix one in the same change.

## Colors

Light palette, with dark in brackets:

- **Face `#c0c0c0` (`#303030`):** every window, button and status bar. **Face light `#dfdfdf`
  (`#3f3f3f`):** hover and alert backgrounds.
- **Bevels:** highlight `#ffffff` (`#5c5c5c`), shadow `#808080` (`#141414`), edge `#0a0a0a`
  (`#000000`). Light comes from the top-left: highlight goes on the top and left edges,
  shadow/edge on the bottom and right. Pressed states swap them.
- **Title bar:** a gradient from primary `#000080` (`#000040`) to `#1084d0` (`#0a5f9e`), with white
  bold text. Put the title text at the left end, where contrast is highest (16:1 / 19.6:1). The
  right end is only 4.0:1 in light mode and carries no text.
- **Text `#000000` (`#eaeaea`)** on faces is 11.5:1 (11.0:1).
- **Muted `#4a4a4a` (`#b4b4b4`):** years, counts, dates, captions. 4.9:1 on face (6.4:1), and
  6.7:1 (5.1:1) on face light. Never lighter than this.
- **Link `#0000a0` (`#9cc4ff`).** Hover inverts it: white on navy (dark text on `#9cc4ff`).
- **Error `#990000` (`#ff8a8a`)**, **success `#0d5c0d` (`#5fd35f`).** These are for text. Use a
  status colour together with a word or an icon, never the colour alone.
- **Focus `#000080` (`#9cc4ff`):** a 2 px outline, offset 2 px, on `:focus-visible`.
- **Desktop `#008080` (`#01090c`):** shows behind the wallpaper, and in `theme-color` for light mode.
- **Well `#ffffff` (`#1b1b1b`)** with **well text `#000000` (`#f2f2f2`):** inputs, lists, sunken
  panels. Text in a well uses well text, not the face text colour.
- **Selection `#000080` (`#0a5f9e`):** the selected row, tab or tile, with white text (16:1 / 6.7:1).
  Also the progress bar's blocks.
- **Card edge:** hi `#ffffff` (`#848484`) on top and left, lo `#6c6c6c` (`#000000`) on bottom and
  right, 1 px. This is what `1px outset` draws on the person page, as fixed colours. Cards use it
  instead of the 3 px bevel, which reads as button chrome.
- **Accent text `#005555` (`#5fd3d3`):** teal as text, 4.8:1 (7.4:1) on the face.
- **Rating fills**, white text, the same in both themes: good `#1e6b2e` (7–10), mid `#7a5d00`
  (5–6), bad `#9c1f1b` (0–4). Average/TMDB-style badge: `#ffc107` with black text.
- **Button fills**, white text: danger `#a80000` (destructive), success `#1e6b2e` (add).
- **On danger `#ffffff` (`#2b0000`):** drawn on the error colour (the alert icon).
- **Disabled text `#808080` (`#7a7a7a`):** 2.2:1 (3.1:1) on the face. Lower than the text rule
  on purpose: it marks a control that does nothing, and WCAG exempts inactive controls. In dark
  mode it has no emboss (`text-shadow: none`); 98.css's white emboss smears on a dark face.

Rules:

- Every text/background pair is at least 4.5:1, or 3:1 for 18 px+ or bold 14 px+. Compute it.
  Hidden states (errors, hovers, focus, open menus) count too, so open them before measuring.
  The one exception is disabled text, above.
- `scripts/palette/palette.py` in the agent tooling prints every pair; it must report
  `failures: 0` after any token change.
- Teal `#008080` / `#00a0a0` is a **fill** colour (progress bars, badges with white text). As text
  on a face it is 2.6:1 / 3.2:1.
- No colour is written inline in a template (`style="color:#700"`). A value that only exists in
  one template cannot follow the theme.

The sign-in page's error colour was `#a80000` (4.33:1 on the face, fails at 11 px) until it moved to
`el/tokens.css`, which has `#990000` (4.90:1).

## Typography

One family: **Pixelated MS Sans Serif** (`static/fonts/el-pixel-sans-{400,700}.woff2`, declared in
`static/css/el/fonts.css`), self-hosted,
with `font-display: swap`, falling back to `'MS Sans Serif', Tahoma, Arial, sans-serif`.
Font smoothing is off (`-webkit-font-smoothing: none`), because the glyphs are drawn on a pixel grid.

| role | size | weight | use |
|---|---|---|---|
| heading | 18 px (20 px above 640 px wide) | 700 | page or window heading, one per window |
| body | 13 px / 1.45 | 400 | default text, buttons, inputs |
| label | 12 px | 400 | form labels, taglines, secondary lines |
| title bar | 12 px | 700 | window titles, ellipsis on overflow |
| caption | 11 px | 400 | status bars, errors, badges. **This is the floor.** |
| primary button | 14 px (16 px on touch) | 700 | the single default action |
| input on touch | 16 px | 400 | stops iOS from zooming on focus |

Nothing renders below 11 px. The font is drawn for 11 px and up, and at 8–10 px the strokes break
apart. On touch screens the labels and buttons step up by one size (12 → 13, 13 → 16). Use `pointer: coarse`
for this, not a width breakpoint. Hierarchy comes from size and weight, not from colour.

## Layout

- **Mobile first.** The site is mostly used as an installed PWA on phones. Design at 390 px
  wide first, then check 768 px and 1024 px. Breakpoints are 480 / 640 / 768 / 1024 px. Do not
  add new ones. One exception exists: dialogs become a bottom sheet at 560 px, their own maximum
  width (`width: min(560px, 100%)`), so the sheet takes over exactly when the window would touch
  both edges.
- **Spacing** steps are 2 / 4 / 6 / 8 / 12 / 16 / 20 px. A window body has 20 px × 18 px padding on
  desktop and 22 px × 18 px on phones. Fields are 14 px apart, and controls in a row 6 px apart.
- **Gutters:** windows sit 12 px from the screen edges on phones, with
  `env(safe-area-inset-*)` added. A window is never wider than the screen. Use
  `width: min(<max>, 100%)` with `box-sizing: border-box`, not `width: 100%` plus margins.
- The **viewport** allows zooming:
  `width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content`.
  Never `user-scalable=no`.

## Elevation & Depth

Depth is drawn only with bevels, the 98 way. A raised element (window, button) has an inset
`box-shadow` stack: edge and shadow on the bottom and right, highlight and face light on the top
and left. A sunken element (input, status-bar field) reverses that. Pressed equals sunken, plus
moving the content 1 px down and right.

The only blurred shadow is the window's cast shadow (`0 10px 30px` at 38% black, 60% in dark).
Badges and cards do not get drop shadows of their own.

## Shapes

Square. `border-radius: 0` everywhere, including inputs (`appearance: none` removes the OS
rounding). A rounded shape is a deliberate exception, such as a status dot, never a default.

## Components

- **Window:** face background, 3 px raised bevel, cast shadow, then title bar, body and optional
  status bar. On phones it takes the full width inside the 12 px gutter.
- **Title bar:** at least 24 px tall, navy gradient, 12 px bold white title with ellipsis. Its
  min/max/close buttons are decoration (`aria-hidden`) unless they do something. A working
  close button has a hit area of at least 32 × 32 px on touch, even though it is drawn at 17 × 15.
- **Button:** face, raised bevel, 13 px text, at least 40 px tall (50 px on touch). `:hover` uses
  face light. `:active` is sunken. `:focus-visible` gets the focus ring. `[disabled]` shows
  disabled-grey text and the progress cursor.
- **Primary button:** one per window, for the Enter-key action. Same as a button, plus a 1 px
  dark ring outside the bevel. 44 px tall (54 px on touch), 14 px (16 px) bold.
- **Field:** a label (12 px, 13 px on touch) above a sunken white input, at least 40 px tall
  (50 px on touch, 16 px text). On focus the border turns the focus colour, plus a 2 px ring.
  An invalid field sets `aria-invalid="true"`, which gives it an error-coloured border, with
  11 px bold error text below it.
- **Checkbox:** drawn by the site, not the OS. 17 px box (22 px on touch), inside a label row at
  least 40 px tall (48 px on touch). The input sits inside its label.
- **Alert:** face-light panel with a 1 px bevel, an icon and 12 px text, `role="alert"`, hidden
  until needed (`[hidden]`).
- **Status bar:** sunken 11 px fields at the bottom of a window. The live one has `role="status"`.
- **Touch targets:** anything tappable is at least 32 × 32 px on `pointer: coarse` and should aim
  for 44 px. If the retro look needs a smaller drawn control, enlarge the hit area with a
  transparent `::after` rather than drawing it bigger.
- **Dialog (`el-dlg`):** a window over the page dimmed to 55 % black, above the navbar
  (z-index 10000). Title bar with a 16 px icon, a body that scrolls (12 px text, 12 px padding),
  then a button bar that does not scroll, then a status bar. `width: min(560px, 100%)`,
  `max-height: calc(100dvh - 32px)`. At 560 px and below it is a bottom sheet: full width, flush
  with the bottom edge plus the safe area, at most 92 % of the screen tall, 8 px side padding so
  text and buttons share one edge. Opening adds `body.el-dlg-open` (page scroll off). It opens in
  140 ms (ease-out pop, a slide-up on phones) and not at all under reduced motion.
  Used by the add dialog and Discover's three pick dialogs.
- **Dialog buttons (`el-dlg-btn`):** a two-column grid, 6 px apart; 12 px text, at least 32 px
  tall (40 px on touch). The default action (`el-dlg-btn-primary`) is bold with the sign-in page's
  1 px dark ring. A toggle that is on uses `aria-pressed="true"`
  and draws pressed. A link with nowhere to go yet uses `aria-disabled="true"` and looks disabled.
- **Pick dialog (`el-pick-*`):** Quickest Watch, Random Movie and Watch Together. A choice row
  (segment buttons, the chosen one bold and pressed), one movie (150 px poster, 104 px on phones,
  runtime badge, name, facts, scores, a clamped description), a reason line held to two lines,
  then Open Movie across the top of the button bar and Watchlist and Next under it. The movie,
  the hourglass, the error and "nothing found" share one grid cell, so the window keeps its height
  in every state. Watch Together adds a fixed-column grid of people and each person's predicted
  rating.
- **Add dialog (`el-add-*`):** one dialog for movies, TV shows, games and books. Tap a result to
  open its details; poster and backdrop pickers open from the details and always return to them;
  Back goes one level out. The bar is Back and Add in every step.
- **Card (`el-card`):** picture on top, text below, the 1 px card edge, presses in when tapped.
- **Progress bar (`el-progress`):** a 10 px sunken well filled with 5 px selection-colour blocks,
  2 px apart (Win98).
- **Tabs (`el-tabs`, `el-tab`, `el-tab-panel`):** Win98 property-sheet tabs; the selected tab is
  taller and overlaps the panel's top edge so the two read as one sheet.
- **Watchlist (`el-wl-*`):** one window. A tab per type with its count, then search, sort, genre
  and country (two rows on phones, one from 768 px), then TV's Watching / Not started / Finished,
  then one sunken list of 64 px rows: a 40 × 60 thumbnail, the title, one line of facts joined by
  " · ", then a progress bar or the scores, and a remove button (32 px, 44 px on touch). Rows are
  one column on phones, two from 768 px, three from 1280 px, drawn 40 at a time. Remove takes
  the row out at once and shows Undo above the navbar for 6 s; the request is sent only if the
  Undo is not pressed. The view (tab, group, search, filters, sort) is kept in the URL.
- **Profile (`el-pf-*`):** one window. The person first: a 64 px picture that opens full size,
  name, online status and "Rating since"; on your own profile, Statistics and Settings buttons.
  Under that a status bar of three facts (ratings, average, hours watched) and the latest
  episode. Then Top rated (a tab per type with its title count, one side-scrolling row of up to
  20 posters), Watchlist (one row of the 20 latest and the total count), Recent activity (12
  rows, Show more adds 12; watchlist additions are left out because they have their own row)
  and People (up to 50, most recently seen first). Posters are sized from the column so 3.4 fit
  across a phone and the fourth always shows a part. Every score's tooltip names whose score it
  is. One column on phones; from 1024 px the person and Recent activity sit on the left (340 px),
  the poster rows and People on the right.
- **Settings (`el-set-*`):** one window, 640 px at most, in the profile's section headings. Each
  group's controls sit on the window face in an etched frame (wells are for lists). A checkbox row
  is the whole label: the box, a 13 px name (14 px on touch) and a 12 px muted hint under it, at
  least 52 px tall on touch. Push for this device is a word (On, Off, Blocked, Unknown) with colour
  as a second cue, then Turn on / Turn off. Save settings is the window's primary button, right
  after the two groups it saves. Buttons in a group share one row at equal widths and wrap when a
  label does not fit. A new API key asks first, because the Stremio addon's URL carries the key.
- **Statistics (`el-st-*`):** one window, rendered on the server; no chart library. A tab per
  media type that has data and the period (All time or a year) are links, so a view has a URL.
  Four facts in sunken status-bar fields, with the change on the year before when a year is
  chosen. Charts are SVG rects the server sizes in percent: a column per month, a column per
  whole-number rating with its count on top. Everything else is a list in a well: name, bar,
  count, average, the whole row a link (genres, decades and countries open the explorer folder
  filtered to what you rated). Lists longer than nine rows show eight and "Show all". Below five
  titles in a period it is a dated list, not charts. Lists ranked by average have no bar column.
  From 1024 px the sections flow into two columns.

## Do's and Don'ts

- **Do** put page CSS in a static file linked from `<head>`, the way the sign-in page loads
  `main.css` and `login.css`. A `<style>` block placed after the markup lets a phone paint raw
  HTML first. base.html hides each page until its styles are parsed, but that is a stopgap, not
  the design: the page still cannot appear until its last style has been parsed.
- **Do** self-host the fonts, CSS and JS that every page needs. The sign-in page makes no
  third-party requests. Inner pages wait on jsdelivr, unpkg and code.jquery.com before first paint.
- **Do** scope a rule that only one page needs with that page's body class, not a `<style>`
  block: the page sets `{% block body_class %}el-page-<name>{% endblock %}` and the rule goes in
  `el/components.css` as `:where(.el-page-<name>) …`, which keeps its old specificity. Discover
  does this (`el-page-discover`, the last block in the file).
- **Do** use the tokens. New tokens go in `el/tokens.css` (light and dark) and in this file.
- **Do** build new UI from `el/components.css` (`el-window`, `el-title-bar`, `el-field`, `el-input`,
  `el-btn`, `el-btn-primary`, `el-checkbox`, `el-alert`, `el-status-bar`, `el-combo` + `el-listbox`,
  `el-result`, `el-chip`, `el-search`, `el-card`, `el-progress`, `el-tabs`, `el-dlg`, `el-wl`,
  `el-pf`, `el-set`, `el-st`). A new
  shared component goes there, with the `el-` prefix, so
  it cannot collide with 98.css, Bootstrap or old page CSS. While inner pages still load 98.css, add
  the component's `button`/`input` overrides to the "98.css guard" block in the same file.
- **Do** make a choice the user must make visible before they need it: Discover's search shows
  "Look in: [type]" under the field at all times, and repeats the type in the placeholder, the
  results header and the status bar.
- **Do** keep a dark override directly after the light rule it overrides. One placed earlier in
  the file loses on source order.
- **Do** honour `prefers-reduced-motion`. Motion is 140 ms for controls and 180 ms for modals,
  with one easing (`cubic-bezier(0.2, 0.9, 0.3, 1)`), animating only transform and opacity. Under
  reduced motion, transitions are off and the wallpaper stops drifting.
- **Do** give every state words, not just colour: `aria-invalid`, `role="alert"`,
  `role="status"`, and disabled buttons whose text says what is happening ("Signing in…").
- **Do** send one `theme-color` per scheme in `<head>`.
- **Do** keep a button bar still. A dialog or card has one bar: the same buttons, in the same
  order, at the same widths, in every state and error path. Only enabled/disabled changes. Never
  swap an action for another under a new name, and show selection with weight or a pressed
  bevel, not a prefix that changes the width.
- **Do** dim content while it loads (`opacity` about .45, `aria-busy`, buttons disabled) instead
  of replacing it with a spinner, so the window keeps its height.
- **Do** name the source of every rating: IMDb where the title has one, otherwise TMDB's score
  labelled TMDB, otherwise no rating.
- **Do** put many items in one side-scrolling row rather than a tall grid when the screen is
  short of height.
- **Do** show a long list (hundreds of items) as compact rows with search and filters, not as
  cards. Build only the part on screen; the watchlist draws 40 rows at a time.
- **Do** add the host of any new external picture to `img-src` in the Content-Security-Policy
  (`traefik/dynamic_conf.yml`). The preview has no CSP, so a missing host only shows on the live
  site.
- **Don't** write a `:root {}` block inside a template. The last block in the document wins for
  the whole page, so an included component can recolour every page that includes it.
- **Don't** reuse a token for a different job. `--win98-dark` meant "bevel grey" in one file and
  "title-bar navy" in seven others, and the result was grey title bars under white text.
- **Don't** go below 11 px, below 4.5:1, or below 32 px tap targets on touch.
- **Don't** disable zoom, round corners, or add a second font.
- **Don't** add Bootstrap, 98.css or jQuery to new work. They are what inner pages still load
  today, and the sign-in page needs none of them.

## Adoption

| area | follows this file |
|---|---|
| Sign-in page | yes: built from `el/tokens.css`, `el/fonts.css`, `el/components.css` |
| Inner pages | same three files. Palette, font, window frame, title bar, buttons: yes, via `theme.css` (maps old classes and token names onto them). Markup on `el-*` classes, type scale, CSS delivery, touch sizes: not yet, one component at a time. 31 templates besides `base.html` still carry a `<style>` block (3 of them components) |
| Discover | yes for CSS delivery: no `<style>` block and one inline style (a computed column count). Its sections, search, add dialog and pick dialogs are `el-*` components; its windows still use 98.css's `.window` markup, coloured by the `el-page-discover` block |
| Watchlist | yes: `el-wl-*` component, tabs and segment buttons from the shared set, no `<style>` block, no inline style |
| Profile | yes: `el-pf-*` component, tabs and chips from the shared set, no `<style>` block, no inline style |
| Settings | yes: `el-set-*` component, shared checkbox, field, alert and status bar, no `<style>` block, no inline style |
| Statistics | yes: `el-st-*` component, tabs from the shared set, no `<style>` block, no inline style, no chart library |
| Yearly recap | the site's own pages: `el-rc-*` component, no `<style>` block. The recap itself (`/kebab/<year>/`) is a package of its own with its own look, installed on the server by `recap_install` and kept out of this repo |
| Explorer | no dark mode |

Measured findings and their status are kept with the agent tooling, in the
`entertainment-list-ux` skill (`references/findings.md`).
