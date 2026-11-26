# UI Design System

## Source of truth

`app/web/static/dashboard.css` is the main design-system file. `app.css` contains supplemental responsive/page rules and `expense-voucher.css` handles expense/voucher printing. `base.html` owns global structure and asset loading. Reuse existing classes before adding selectors.

## Typography and variables

The current override applies Roboto to the complete UI:

```css
:root{--nav-width:228px;--nav-collapsed-width:72px;--control-height:42px;--card-radius:12px}
html,body,button,input,select,textarea,table{
  font-family:Roboto,"Segoe UI",Arial,Helvetica,sans-serif!important
}
```

Roboto is currently a font-family preference, not a bundled webfont. A laptop without Roboto falls back to Segoe UI/Arial.

Core variables include `--ink`, `--muted`, `--paper`, `--line`, `--surface`, `--surface-2`, `--primary`, `--primary-strong`, `--primary-soft`, `--success`, `--danger`, `--topbar`, `--shadow`, `--control-height` and card/navigation dimensions.

## Themes

The `<body>` receives `data-theme="light|dark"` and `data-accent="purple|blue|red|green"`. Purple is the default. Blue, green and red override the three primary color variables. Dark mode replaces surface, text, line, success, danger and topbar values, with accent-specific dark overrides. Appearance is saved by `/appearance` and displayed at `/settings/appearance`.

The current sidebar and attached flyouts inherit `--primary`; text is white in the final override. Earlier black-submenu rules remain earlier in the cascade but are superseded. Treat the final rules near the end of `dashboard.css` as authoritative.

## Sidebar and flyouts

- Expanded width: `228px`; collapsed width: `72px`.
- `body.nav-collapsed` hides labels/carets on desktop; state is stored in `localStorage`.
- Desktop fine-pointer hover opens the corresponding flyout immediately.
- `placeFlyout()` positions it flush beside the sidebar and clamps it within the viewport.
- Small groups use one column; `.nav-flyout-wide` uses two columns.
- Tablets/touch use click/tap. Mobile (`<=760px`) turns the sidebar into an off-canvas drawer and flyouts into in-flow one-column lists with no horizontal overflow.
- Keyboard: arrow keys move into/through a flyout, Left returns to its trigger, Escape closes it.

Navigation functions in `navigation.js`: `closeFlyout`, `placeFlyout`, `openFlyout`, `closeMobile`, plus pointer, click, keyboard, resize and persisted-collapse handlers.

## Cards and dimensions

```css
.metrics{grid-template-columns:repeat(6,minmax(0,1fr));gap:8px}
.metrics article,.metrics>a{min-height:62px;padding:8px 11px!important}
.report-cards{grid-template-columns:repeat(auto-fill,minmax(190px,260px))!important;gap:8px!important}
.report-cards>a{min-height:68px;padding:10px 12px!important}
```

Tablet metrics use three columns. Mobile retains compact cards and switches to one column at `520px`. Panels use `--card-radius`, `--card-border` and `--card-shadow`.

## Buttons

- Primary: `.action-button`, `.primary`, form/page action buttons; filled `--primary`, white text, 42px control height.
- Secondary: `.action-secondary` or filter links; transparent with primary border/text.
- Destructive: `.action-danger`, `.danger`, `.danger-button`; fixed red `#b4232f` with white text.
- Table-local non-destructive buttons use compact outlined styling.

Do not create page-specific blue/green button rules when one of these states fits.

## Tables and forms

Table headings are uppercase, 700 weight and pure black in light mode:

```css
th{font-weight:700!important;color:#000!important;font-size:12px}
body[data-theme="dark"] th{color:#f8f6ff!important}
th,td{padding:10px 11px}
```

Inputs, selects and textareas use the current surface, line color, Roboto and `--control-height`. `.form-grid` is the standard two-column form layout; it becomes one column at `760px`. `.filter-bar`, `.analytics-filters`, `.inventory-form` and `.compact-form` are shared layout components.

## Breakpoints

- `>1250px`: wide filters and six-column compact KPI rows.
- `1101–1250px`: intermediate grids.
- `761–1100px`: three-column metrics, compact flyout width and tablet layouts.
- `<=760px`: drawer navigation, in-flow flyouts, single-column forms, two-column cards where space permits.
- `<=520px`: one-column KPI/report cards.
- Feature-specific POS breakpoints also exist at 1150px and 900px.

## Reuse rule

Start with an existing screen that has the desired pattern, reuse its semantic class, and make any broadly applicable adjustment in the shared rule. Add a new class only for a genuinely different component. Test light/dark, all accents, expanded/collapsed navigation and 360px/768px/desktop widths.

