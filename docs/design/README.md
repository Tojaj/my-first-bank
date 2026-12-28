# My First Bank: design handoff

The chosen design is "Ranní obloha" with home card 1 and envelope detail B (chosen by the owner on 2026-12-24).

- `index.html`: a child, an envelope and the summary of a deposit. `more.html`: all children, an archived envelope, both simulators and the history of a child.
- `forms.html`: what a parent changes: deposit, withdrawal, transfer, correction, interest, matching, envelopes, the "Další" menu and the summaries.
- `bank.html`: first setup, sign-in, settings, passwords, backup, restore, deletion and error pages.
- `parts.html`: every part with its states.
- `mfb.css`: the whole design, plain CSS. This is the file to take into the app.
- `demo.css`: only lays out the two reference pages. Do not copy it.
- `icons/`: 31 SVG files. `fonts/`: the font and its licence.

There are no inline styles, no scripts and nothing loaded from the internet. Names and amounts are invented samples.

## Colours

Ratios are the lowest on that surface, rounded down. The minimum is 4.5.

| Use | Text | Background | Ratio |
| --- | --- | --- | --- |
| Text on white | `#2b1a3d` | `#ffffff` | 15.9 |
| Quiet text on white | `#66577a` | `#ffffff` | 6.5 |
| Quiet text on paper | `#66577a` | `#f7f4fd` | 6.0 |
| Quiet text on sky, darkest point | `#66577a` | `#fbd3e2` | 4.8 |
| Primary button | `#ffffff` | `#6a2c91` | 8.8 |
| Primary, hover | `#ffffff` | `#5a237d` | 10.6 |
| Primary, pressed | `#ffffff` | `#491a67` | 12.9 |
| Header while unlocked | `#ffffff` | `#491a67` | 12.9 |
| Secondary button | `#6a2c91` | `#ffffff` | 8.8 |
| Secondary, hover | `#6a2c91` | `#f3ebf8` | 7.5 |
| Secondary, pressed | `#6a2c91` | `#e6d6ef` | 6.3 |
| Not available | `#66577a` | `#ffffff` | 6.5 |
| Error | `#a3182f` | `#ffffff` | 7.6 |
| Error banner | `#a3182f` | `#fff0f1` | 6.9 |
| Warning banner | `#6b4700` | `#fff0d6` | 7.3 |
| Own icon | `#6a2c91` | `#efe5fb` | 7.2 |
| Bonus icon | `#a82342` | `#ffe5e9` | 5.9 |
| Interest icon | `#7a4c00` | `#fff0d6` | 6.5 |
| Amount in the interest banner, darkest point | `#7a4c00` | `#fef4f8` | 6.8 |
| Interest line on the sky, darkest point | `#7a4c00` | `#fbd3e2` | 5.4 |
| Link on the sky, darkest point | `#6a2c91` | `#fbd3e2` | 6.5 |
| Quiet text on the archived sky | `#66577a` | `#e3e0ea` | 5.0 |
| Quiet text on the default answer | `#66577a` | `#e6dcfb` | 4.9 |
| Final button | `#ffffff` | `#a3182f` | 7.6 |
| Final button, second | `#a3182f` | `#fbd9dd` | 5.8 |
| Done banner | `#0a5f4e` | `#ddf5ec` | 6.6 |
| Tooltip | `#ffffff` | `#2b1a3d` | 15.9 |

Each envelope gets one of six colour classes. Use the envelope's fixed order in the child's list: `env-1` to `env-6`, then again from 1. Nothing needs to be stored. The same class goes on the card and on the `.page` of the detail. Colour never carries meaning, because the name is always there.

| Class | Card, top to bottom | Bar, left to right | Strong text | Quiet text | Page quiet text on the sky |
| --- | --- | --- | --- | --- | --- |
| `env-1` | `#ffcfae` `#ffdcd8` `#fff3f3` | `#d83a5e` `#ff9d5c` | `#8f1f3c` 6.0 | `#79405a` 5.4 | 4.8 |
| `env-2` | `#b9dffb` `#d8e6ff` `#f1f5ff` | `#3560d8` `#62b6f2` | `#2546a6` 5.9 | `#43547f` 5.3 | 4.7 |
| `env-3` | `#bfecd0` `#d8f4ea` `#f1fbf8` | `#0c8068` `#5cc9a7` | `#0a5f4e` 5.8 | `#33615a` 5.3 | 5.3 |
| `env-4` | `#d9c8f7` `#e9def9` `#f7f3fd` | `#6f3fc0` `#b78ae8` | `#5a2f9c` 5.8 | `#5c4a7d` 4.9 | 4.6 |
| `env-5` | `#ffe09a` `#ffeec6` `#fff9ea` | `#b56a00` `#f2b632` | `#6f4700` 6.3 | `#6a5430` 5.6 | 5.1 |
| `env-6` | `#c9d3e0` `#dfe5ee` `#f4f6fa` | `#43556f` `#8fa3be` | `#33435a` 6.6 | `#4a5769` 4.8 | 4.5 |

Main text `#2b1a3d` has at least 10.2 on every card.

## Type

Plus Jakarta Sans, variable, SIL Open Font License 1.1, two files (Latin and Latin Extended, with all Czech letters). Sizes are in `rem`, so they follow the browser's text size. Large amounts are also capped by screen width.

| Use | Size at 100 % | Weight |
| --- | --- | --- |
| Main amount | 68 px, at most 19 % of the width | 800 |
| Envelope name in the detail | 28 px | 800 |
| Name on a card | 28 px, at most 10 % of the width | 800 |
| Amount on a card | 30 px, at most 9 % of the width | 700 |
| Page title | 21 px | 700 |
| Sheet heading | 19 px | 700 |
| Goal line in the detail | 17 px | 400, amount 700 |
| Body, buttons | 16 px | 400, 700 |
| Notes, dates, help | 15 px | 400 to 600 |
| Labels under the money sources | 14 px | 400 |

The currency is 58 % of the number's size and lighter. Put a non-breaking space between thousands and before `Kč` and `%`.

## Spacing and shape

- Page side margin 16 px, width at most 512 px, centred on wide screens.
- 20 px between blocks, 16 px between cards, 20 px inside cards, 14 px between rows in a card.
- Radius: 28 px cards and sheets, 24 px banner, 16 px fields, fully round buttons and bars.
- One shadow, `--shadow`, barely visible. Card hover makes it slightly stronger.
- Buttons and fields are at least 48 px high, main ones 52 to 58 px. Round actions are 60 px.

## Parts

| Part | Class | States and rules |
| --- | --- | --- |
| Header | `.top` | Child view: the name of the app and "Odemknout". The change buttons are not rendered. |
| Header while unlocked | `.top.unlocked` | A dark bar that stays on the screen, as wide as the window: an open padlock, "Odemčeno pro rodiče" (a link to the home page) and a white "Zamknout" with a closed padlock. The focus ring is white. Error pages keep the light header. |
| Banner | `.banner`, `.warn`, `.error`, `.ok`, `.wait` | Information, warning, error, done, please wait. Each has its own icon, border and words. In the interest banner the credited amount is bold in `--interest-ink`, the rest of the sentence is lighter. |
| Envelope card | `.card` | Rest, hover, pressed, focus, goal reached, no goal, long name. The whole card is one link. |
| Progress bar | `progress` | A real `<progress>`. Its `aria-label` says name, balance, goal and percent. Cap the value at 100, but write the real percent. |
| Bar with bubble | `.goal` | Start, on the way, reached. "Chybí" is normal text, never red. |
| Buttons | `.btn`, `.act` | Rest, hover, pressed, focus, not available, saving. One primary button per screen. |
| Form field | `.field` | Empty with help, focus, error, not available. |
| Choice, tick box | `.choices`, `.check` | Native inputs in rows of at least 48 px. |
| Part of a deposit | `.part-row` | The field wears the colour of its envelope. |
| Summary | `.review` | Name on the left, value on the right. The new balance is strong. |
| Menu | `.menu`, `.menu-list` | "Další" and the settings. Rows of 56 px, the final step last and red. |
| Final step | `.btn.danger`, `.btn.danger-line` | Only for deleting or replacing the bank. Ending a rule is red in the menu. |
| Table | `.table` | Scrolls inside its own frame if it does not fit. |
| Error page | `.oops` | Icon, title, what to do, one button. |
| Error | `.field-error` | Says what is wrong, that nothing was saved, and what to do. Link it with `aria-describedby` and set `aria-invalid`. |
| Label | `.note` | Icon and words. Interest shows icon and percent only; the words are hidden for screen readers. |
| Interest and bonus facts | `.facts` | Detail only. Says in words whether the rate is the envelope's own or the bank's. |
| History row | `.history` | Icon, type, date, amount with a sign. Other facts, such as the note or the calculation of the interest, go below the date, one per line. "Opravit" shows only when unlocked. Has an empty state. |
| History filter | `.filter` | Closed at first, so that a child sees the history and not a form. Also holds the search in notes. |
| Money sources | `.sources`, `.totals` | Withdrawals, transfers and unclassified corrections always show, also at 0 Kč. A child's page leaves out transfers. |
| "Z toho úroky" | `.inside` | Right under the balance of an envelope. |
| Caption of an envelope | `.about` | Below that line, with working links. The editing is behind "Další". |
| Child card, link row | `.kid`, `.link` | White, so that only envelopes carry colour. |
| Archive | `.archived`, `.archive` | Last on the page, white with a dashed border, no bar and no rate. An archived envelope has a grey sky, a message and "Obnovit obálku" when unlocked. |
| Simulator | `.known`, `.choices`, `.answer` | The answer is the app's own sentence with the number that answers the question in `<strong>`. |
| Charts | `.half`, `.chart` | Same facts in words next to each. Has an empty state. |

### How to build the less usual ones

- **Bubble.** An inline SVG with two nested `<svg x="…%">`. For percent `p` limited to 0 to 100, the pill uses `x` limited to 10 to 90 and the arrow `x` limited to 4 to 96. This needs no inline style.
- **Half ring.** One path drawn three times with `pathLength="100"`. For each source, `stroke-dasharray` is its percent minus 1 for the gap, then `200`. `stroke-dashoffset` is minus the sum of the percents before it. Leave out a source with 0 %, and never let a dash go below 0.5. It counts only money that came in; withdrawals stand below.
- **Balance chart.** Steps, not slopes, because the balance changes only at a movement. `x = 46 + 256 × day / days`, `y = 12 + 156 × (1 − balance / axis maximum)`. Its text does not grow with the browser's text size, so keep the sentence below it.
- **Filter.** A native `<details>`. The server adds `open` when a filter is on. It works with the HTMX swap of `#history` as it is.
- **Two questions in the simulator.** CSS `:has()` hides the field that the chosen question does not use. Wrap the fields in `.ask-goal` and `.ask-weeks`.
- **Where a deposit goes.** One list of radio buttons (`.choices`): the envelopes, a separator (`.or`), then the two ways to split. `.mark` holds the icon; with a class `env-…` the icon takes the colour of the envelope. CSS `:has()` hides the `.part-row` fields until "Podle částek" is selected.
- **Interest of one envelope.** "Jen tato obálka" is always selected at first, with the rate visible. CSS `:has()` hides the rate, its sentence about a year and the note below the form when "Jako celá banka" is selected.
- **"Další".** A `popover` that slides over the bottom of the page, opened by `popovertarget`, without a script. A browser without popover support would show it always open, which still works.
- **Explanation.** The info button opens a `popover`, which needs no script.
- **Saving.** HTMX adds `.htmx-request`; the button then shows "Ukládám…".
- **Header while unlocked.** `position: sticky`, with `scroll-margin-top` on what follows it, so that it covers neither the focus nor the target of a link. With large text on a phone it gets lower, and in a window under 18 em high it scrolls away. HTMX asks for the header again when write mode ends, so a page left open changes to the light one by itself.
- **Icons.** One SVG sprite in the base template and `<use href="#i-…">`, always with `aria-hidden="true"`. They take the text colour.
- **Motion.** 0.15 to 0.2 seconds on hover and press only. Off when the person asked for reduced motion.

## Checked

All five pages were measured in Chromium at 320, 390 and 1300 px, and at 320 px with text at 200 %. Nothing scrolls sideways or is cut off, and no button, link or field is under 48 px. Not checked: Safari, Firefox, a real phone, a real screen reader.

## Specification

Section 7 of the specification already matches the design (#186). The bar shows percent and goal, while "zůstatek / cíl" is in its screen reader label. Whether the rate is own or shared moves from the list to the detail.

## Texts

Where the app already has a text for something, keep the app's text. These texts are new: "Filtrovat a hledat", "Co obálce pomáhá", "přibylo", "Chybí", "Vysvětlit", "Zavřít" and the explanation of the money sources.

## Other pages

These pages have no drawing of their own, because they repeat one that has:

- bonus, name of a child, interest of the whole bank, day of the interest: a form as in `forms.html`
- the other summaries, also the last step of the setup: as the summary of a transfer
- new parent: as the first account
- expired page, "Nepovolená akce", "Nesrozumitelný požadavek", unreadable data: as the error pages
- state of the bank above every page: the banners in `parts.html`
- ended rules in the detail of an envelope: a sheet with `.review`

Give `.page` a `min-height` of `100vh` in the app, so that the colours of a short page reach the bottom.
