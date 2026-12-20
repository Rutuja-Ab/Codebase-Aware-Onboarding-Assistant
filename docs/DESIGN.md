# DESIGN: CodeTrace — Codebase-Aware Onboarding Reference

**Status:** v1.2 (Production UX refinement: unified single-row shell, CodeTrace branding, read-only sample mode across all tabs, restrained 3-tone syntax highlighting, and decluttered landing/composer) · **Source of truth for:** visual design and UX · **Depends on:** PRD.md (screens S1–S10, states in §10), ARCHITECTURE.md §4 (frontend, rendering safety), API.md (error codes, events) · **Audience:** coding agent and owner

**Product name:** **CodeTrace**  
**Wordmark:** The product name **CodeTrace** in `text` (weight 600), preceded by a `12px × 12px` solid `accent-2` (coral) square (`2px` radius). That square is the only logo mark in MVP.

---

## 0. How to Use This Document

- Everything visual comes from **tokens** (§3–§5). Components use tokens only. **No hard-coded colors, sizes, radii, or durations inside components.**
- Before creating a component, check the inventory (§6). Reuse or extend it. A genuinely new component or token must be added to this document in the same change.
- **[DS#]** marks a decision record (§16). Use the stated defaults.
- Rendering safety rules for model and repository text come from ARCHITECTURE §4.4 and override any visual preference here.
- **No prototype chrome:** Never render debug screen-switchers, meta-banners, or placeholder product names in the application.

---

## 1. Visual Direction and Principles

### 1.1 Direction: "a good technical reference"
CodeTrace helps engineers read and navigate unfamiliar codebases. It should feel like a well-crafted technical reference crossed with a code review tool: **calm, dense enough for professionals, text-first, and code-forward.** Warm neutral surfaces, a teal accent for actions and citations, a warm coral accent for brand and active navigation emphasis, small color-coded tags for source types, restrained 3-tone semantic code contrast, and monospace for anything that is a path, symbol, or commit. The interface stays out of the way of the answer and its evidence.

### 1.2 Principles
1. **Evidence is the hero.** Sources, paths, and line ranges are as visible as the answer. A claim without a visible source looks incomplete.
2. **Text first.** Reading comfort (line length, contrast, spacing) beats decoration.
3. **Two accents with strict roles.** Teal is for actions, links, and sources. Coral is for brand and active navigation emphasis. Source types get small color-coded tags. Color never carries meaning alone.
4. **Honest states.** Loading, empty, partial, and failed states are designed, not afterthoughts. The UI never implies certainty the system doesn't have ("partially unsupported", "insufficient evidence").
5. **Consistent over clever.** The same job looks and behaves the same everywhere.
6. **Quiet motion.** Motion explains change. It never entertains.

### 1.3 Avoid (generic AI-product patterns)
No purple or blue-violet gradients, glassmorphism, glowing borders, or mesh backgrounds. No sparkle or robot icons, no assistant avatar, no chat bubbles with tails, no typing-dots gimmick (use a status line). No hero illustrations, stock imagery, three-card feature grids, benchmark bar charts on the landing page, or testimonial blocks. No emoji as icons or decoration. No oversized rounded cards or heavy drop shadows. No exclamation marks or "Oops" copy.

---

## 2. Implementation Approach (for the agent)

- Tokens are defined **once**, as CSS custom properties in a single `tokens.css` stylesheet, and referenced everywhere. Components use plain CSS (modules or scoped files). **No UI framework or component library (no Tailwind)** per ARCHITECTURE §2 **[DS-1]**.
- **Fonts:** IBM Plex Sans and IBM Plex Mono (weights 400, 500, 600), self-hosted or loaded cleanly per CSP rules **[DS-7]**.
- **One icon family** (outline style, 1.5 px stroke, 16 px and 20 px sizes). Use a single open-source set (e.g., Feather/Lucide outline icons) and use only it **[DS-2]**. Icons never appear without an accessible name or adjacent text unless purely decorative (`aria-hidden="true"`).
- **Theme:** Supports both light and dark token palettes, defaulting to system preference (`prefers-color-scheme`) with a minimal Sun/Moon `IconButton` toggle in the `TopBar` (`data-theme="dark"`) so reviewers and users can switch themes on demand **[DS-3]**.

---

## 3. Color

Values below are chosen to meet WCAG 2.2 AA. **Verify every pair with a contrast checker when implementing** and fix any that fail.

### 3.1 Core tokens
| Token | Light | Dark | Use |
|---|---|---|---|
| `bg` | `#FAFAF7` | `#141412` | Page background |
| `surface` | `#FFFFFF` | `#1C1B19` | Panels, inputs, code block headers, top bar |
| `surface-subtle` | `#F3F2EE` | `#24231F` | Code background, table headers, hover rows |
| `border` | `#DDDBD3` | `#34332E` | Dividers, panel borders |
| `border-strong` | `#8A877C` | `#737067` | Input borders, emphasized dividers |
| `text` | `#1C1B18` | `#ECEAE3` | Body and headings |
| `text-muted` | `#5C5A52` | `#A8A59A` | Secondary text, metadata |
| `accent` | `#0F5E59` | `#5CC4BB` | Primary actions, links, citation chips, focus ring |
| `accent-hover` | `#0A4A46` | `#7AD6CE` | Hover and pressed accent |
| `accent-subtle` | `#E3F0EE` | `#17302E` | Citation chips, selected rows, landing example band |
| `on-accent` | `#FFFFFF` | `#0B1F1E` | Text on accent fills |
| `accent-2` | `#C2410C` | `#F59E6B` | Brand and emphasis: wordmark square, active tab underline, landing headline underline |
| `accent-2-text` | `#9A3412` | `#F7B48A` | Coral-colored text and icon tiles |
| `accent-2-subtle` | `#FDEBDD` | `#35200F` | Tinted backgrounds: empty-state icon tiles |

### 3.2 Semantic tokens
| Meaning | Text/icon (light / dark) | Background (light / dark) |
|---|---|---|
| Success | `#1E6B34` / `#6FD08A` | `#E6F2E9` / `#15281B` |
| Warning | `#8A5A00` / `#E5B84A` | `#FBF0D9` / `#2E2410` |
| Danger | `#B3261E` / `#FF8A80` | `#FBE9E7` / `#3A1815` |

Neutral information uses `surface-subtle` with `text`. There is no separate "info blue".

### 3.3 Source-type tag colors
Used only for small tags and icons that identify what kind of source something is. Text sits on its own tint, and every tag always has an icon and a text label.

| Type | Text (light / dark) | Tint (light / dark) |
|---|---|---|
| Code | `#0F5E59` / `#5CC4BB` | `#E3F0EE` / `#17302E` |
| Doc | `#1D5FA8` / `#86B6F0` | `#E4EDF8` / `#15243A` |
| Commit | `#9A3412` / `#F7B48A` | `#FDEBDD` / `#35200F` |
| Issue / PR | `#6B5B00` / `#E3CF6B` | `#F4EFD2` / `#2E2A10` |

### 3.4 Restrained 3-tone semantic code tokens **[DS-4]**
To keep code blocks scannable without rainbow syntax clutter, `CodeBlock` uses three restrained tones alongside `text`:

| Token | Light | Dark | Use |
|---|---|---|---|
| `syn-comment` | `#6D6A60` | `#8D897E` | Comments and docstrings |
| `syn-keyword` | `#1C1B18` (weight 600) | `#FFFFFF` (weight 600) | Language keywords and declarations |
| `syn-literal` | `#0F5E59` | `#5CC4BB` | Strings, type literals, and inline code literals |

### 3.5 Color budget & rules
- Neutrals cover at least 85% of any screen. Coral appears in only a few small places per screen (wordmark square, active tab underline, landing headline underline, empty-state icon tiles). Teal fills appear on **one primary action per view**.
- **No gradients anywhere.** Color is always flat.
- Coral is never used for errors or warnings. Those use the danger and warning tokens.
- **Never use color alone** to convey status or type. Pair it with an icon and a text label.
- Links are accent-colored **and underlined**.

---

## 4. Typography

| Role | Family | Notes |
|---|---|---|
| UI and prose | IBM Plex Sans | Fallback: system UI sans-serif. |
| Code, paths, symbols, SHAs | IBM Plex Mono | Fallback: system monospace. |

| Token | Size / line height | Weight | Use |
|---|---|---|---|
| `text-xs` | 12 / 16 px | 400–500 | Captions, badges, line numbers, tooltips |
| `text-sm` | 14 / 20 px | 400–500 | Dense UI, tables, metadata, buttons |
| `text-base` | 16 / 24 px | 400 | Body, answers, guides |
| `text-lg` | 18 / 28 px | 500–600 | Questions in a thread, lead text |
| `text-xl` | 22 / 30 px | 600 | Section titles |
| `text-2xl` | 28 / 36 px | 600 | Page titles |
| `text-3xl` | 36 / 44 px | 600 | Landing headline only |
| `code` | 13 / 20 px | 400 | Inline and block code |

**Rules**
- Weights used: 400, 500, 600 only.
- **Reading measure:** answer and guide text is capped at 72 characters wide (`72ch` / `720px`). Code blocks scroll horizontally, never wrap awkwardly.
- Sentence case everywhere. No all-caps text.
- **Monospace is reserved** for: file paths, symbol names, commit SHAs, line ranges, issue and PR numbers, and code. Never for decoration.
- Numbers in counts, progress, and tables use `font-variant-numeric: tabular-nums`.
- Page titles are one per page (`h1`). Headings never skip levels.

---

## 5. Spacing, Layout, Shape, Elevation

### 5.1 Spacing scale (4 px base)
`space-1` 4 · `space-2` 8 · `space-3` 12 · `space-4` 16 · `space-5` 24 · `space-6` 32 · `space-7` 48 · `space-8` 64.  
Use only these values. Inside components, use 8/12/16. Between sections, 24/32/48.

### 5.2 Layout
| Rule | Value |
|---|---|
| TopBar height | `48px` sticky single-row header |
| Page max width (lists, guides, inspector) | `1040px`, centered, `24px` side padding |
| Reading column (landing, answers, guides, settings) | `720px` max |
| Workspace (`S5`) | Collapsible thread sidebar `240px` · fluid conversation (`max 720px` inner) · source panel `420px` |
| Form / Error column (`S3`, `S10`) | `560px` max |
| Vertical rhythm | Related items 8–12 px apart, groups 24 px, sections 32–48 px |

### 5.3 Shape and elevation
- Radii: `radius-sm` `4px` (inputs, chips, badges, buttons) · `radius-md` `8px` (panels, dialogs, code blocks). Nothing rounder, except the focus ring follows the element.
- **Borders define structure, not shadows.** Panels have a `1px` `border`. One shadow token (`shadow-overlay`) is used **only** for menus, popovers, tooltips, overlays, and dialogs.
- Density: **compact by default** (control height `32px` desktop, `28px` small). On touch screens (`< 640px`), controls are at least `44px`.

---

## 6. Component Inventory

All components implement: default, hover, focus-visible, active, disabled, plus loading and error where relevant.

### 6.1 Actions
| Component | Variants / rules |
|---|---|
| **Button** | `primary` (accent fill, one per view), `secondary` (border), `ghost` (text), `danger` (danger text with border, filled solid `danger-solid` only inside the final confirm step). Sizes `md` (`32px`) and `sm` (`28px`). **Loading** shows an inline spinner and keeps label and width. Never disable a submit button merely because a form is invalid. |
| **IconButton** | Always has an accessible `aria-label` and `title` tooltip. Minimum `32px` hit area (`28px` compact, `44px` on touch). |
| **Link** | Accent-colored, underlined (`text-underline-offset: 2px`). External links show an "opens in new tab" icon, `sr-only` text, and `rel="noopener noreferrer"`. |

### 6.2 Form controls
| Component | Rules |
|---|---|
| **TextInput / Textarea** | Label above, always visible (or `sr-only` for compact inline search inputs). Optional helper text below. Error text replaces helper text and is linked with `aria-describedby`. Border `border-strong`. |
| **Select** | Native select styling with `border-strong` and `32px` height. |
| **ToggleChips** (source-type filter) | Multi-select chip row with visible selected state (`accent-subtle` fill, `accent` border, check icon on `All`), not color alone. |
| **ConfirmDialog** | Focus-trapped modal (`role="dialog"`, `aria-modal="true"`). Destructive confirmations require **typing the exact repo name** (`owner/name`) before enabling the solid danger button. |

### 6.3 Feedback
| Component | Rules |
|---|---|
| **StatusBadge** | Icon + text. Repo: `indexing` (accent, spinner), `ready` (success, check), `failed` (danger, alert). |
| **InlineAlert** | Four tones: `neutral`, `success`, `warning`, `danger`. Icon, short title, one-sentence body, optional action. Sits in the flow near its cause. |
| **Banner** | Page-level `InlineAlert` for conditions affecting the whole page (session expired, service unavailable). |
| **Toast** | Only for low-importance confirmations ("Copied to clipboard", "Feedback saved", "Guide downloaded as Markdown"). Auto-dismiss after 4–5 s. Never for errors the user must act on. |
| **Skeleton** | Matches the shape of asynchronous content it replaces. Static under reduced motion. Never shown when sample/local data is already available. |
| **Spinner** | Inline only, for actions under ~2 s or active stage icons. |
| **ProgressStages** | Vertical stepper: each stage has an icon state (`done`, `active` with spinner, `pending`, `failed`), title, and tabular metadata count (`1,240 of 1,420 files`). |
| **EmptyState** | `32px` coral-tinted icon tile (`accent-2-text` on `accent-2-subtle`), title, one sentence, primary action, optional secondary link. No illustrations. |
| **QuotaIndicator** | Plain tabular text: `"38 questions left today"`. Switches to warning style at 5 or fewer. At zero shows reset time. |

### 6.4 Unified Structure & Navigation
| Component | Rules |
|---|---|
| **AppShell** | Single `48px` sticky `header` (`TopBar`) + `main` content. Skip-to-content link first. **Do not stack separate breadcrumb and tab rows beneath the TopBar.** |
| **TopBar** | Left: Coral square + **CodeTrace** wordmark (links home). When inside a repository (`S5`, `S7`, `S8`, `S9`), the TopBar also renders the inline **Breadcrumb** (`Repositories / owner/name`) and **RepoTabs** (`Ask · Guide · Files · Settings`) separated by `1px` vertical dividers. Right: `Sample repo · Read-only` pill (when anonymous in a repo), `QuotaIndicator` (when signed in), Sun/Moon theme toggle `IconButton`, and User Menu (or `"Sign in with GitHub"`). |
| **RepoTabs** | Tabs inside `TopBar`: **Ask · Guide · Files · Settings**. Active tab has a `2px` `accent-2` (coral) bottom underline and `text` at weight 600. **All four tabs remain visible and accessible in read-only sample mode** so evaluators can inspect every screen without GitHub OAuth friction. |
| **Table** (repo list) | Real table semantics (`table`, `thead`, `th scope="col"`). Row name is an underlined mono link. |
| **Popover / Menu** | Keyboard operable (`Esc` closes, focus returns to trigger). |

### 6.5 Content
| Component | Rules |
|---|---|
| **MarkdownContent** | Sanitizing renderer for answers and guides (ARCHITECTURE §4.4). See §6.6. |
| **CodeBlock** | `surface-subtle` background, `1px` border, mono `13px`, file/language header with **Copy** button, focusable horizontal scroll container, line numbers in `text-muted`, highlighted cited lines in `accent-subtle`, and restrained 3-tone semantic tokens (§3.4). |
| **CitationMarker** | Inline `[n]` rendered as a compact chip: mono number, `accent-subtle` background, `accent` text, `4px` radius. Wrapped with a lightweight hover/focus **tooltip** showing `file:lines` (`create-route-tree.ts:42–89`), while clicking opens `SourceViewer` and focuses its heading. |
| **SourceList** | Compact list under an answer: `[n]` marker number, color-coded `SourceTypeTag` (icon + label), and `path:lines` (mono). Each item opens `SourceViewer`. |
| **SourceViewer** | Right-hand side panel (`420px`) with `SourceTypeTag`, middle-truncated path heading, close button (`Esc`), line range + symbol metadata, `CodeBlock` with real line numbers, and footer with commit SHA + `"Open on GitHub ↗"` link. |
| **FeedbackControl** | Two text buttons with icons, `"Helpful"` and `"Not helpful"`. **Rendered only for signed-in users** (hidden in read-only sample mode to avoid non-persistent UI clutter). Optional comment input appears when `"Not helpful"` is selected. |
| **ChunkCard** (inspector) | Symbol name (mono, 600), kind badge (`function`, `method`, `block`), method badge (`ast` in accent-subtle vs `fallback` in neutral), parent symbol, line range, token count, and expandable `<details>` source block. |
| **FileList** (inspector) | Searchable by path prefix and filterable by method (`All · AST · Fallback`). Displays middle-truncated path, method badge, and tabular chunk count. |
| **VersionSelect** | Native `<select>` listing guide versions with version tag and short SHA (`v1.2 · 8f3a1c9`). |

### 6.6 Markdown content styling & safety
- Headings inside answers scale down one level (`h1` renders as `text-xl`) so they never compete with page titles.
- Inline code: mono, `surface-subtle` background, `4px` radius, `1px 5px` padding.
- **Images are never loaded.** Remote images render as `"Image not shown (remote images are blocked)"`. Raw HTML is never rendered. Only `https://` links become clickable links.

### 6.7 Data display conventions
| Data | Display |
|---|---|
| Commit SHA | First 7 characters, mono, tabular, with copy action. Full SHA in tooltip. |
| File path | Mono, **middle-truncated** with filename always visible. Full path in `title` tooltip. |
| Time | Relative (`"2 hours ago"`), absolute local time in tooltip. |
| Counts | Thousands separators (`14,820`), tabular figures. |
| Source type | Color-coded tag: outline icon + label (`Code`, `Doc`, `Commit`, `Issue / PR`) per §3.3. |
| UI label for citations | **"Sources"** (never "citations"). |

---

## 7. Navigation Model

```
Landing (S1) ──(Explore sample / Try URL)──► Workspace (S5, read-only sample mode)
   │                                              └─ TopBar tabs: Ask · Guide · Files · Settings
   │
   └─(Sign in with GitHub)──► Repositories (S2) ──► Add repository (S3) ──► Indexing progress (S4) ──► Workspace (S5)
```

- Top-level and repository-level navigation are unified inside the single `48px` `TopBar`.
- Current location is always clear via the inline breadcrumb and active `RepoTab` (`aria-selected="true"` with `2px` coral underline).
- In read-only sample mode, all four `RepoTabs` (**Ask · Guide · Files · Settings**) are accessible; mutating actions (`Regenerate`, `Re-index`, `Delete`) display clear read-only guidance or prompt sign-in rather than hiding screens.

---

## 8. Forms

1. **Label above the field**, always visible (or `sr-only` for compact toolbar search inputs). Placeholders show examples only.
2. Mark optional fields `"(optional)"`.
3. **Validate on submit**, then on blur after a first error. Never validate while typing the first time.
4. Errors: text in `danger`, outline alert icon, specific and actionable, linked with `aria-describedby`. Focus moves to the first invalid field on submit.
5. **Preserve input** after any error.
6. Enter submits single-line forms. In the question composer (`S5`), **Enter sends and Shift+Enter inserts a newline**.

### 8.1 Add-repository form (`S3`)
- Title: `"Add repository"`.
- Field label: `"Public GitHub repository URL"`, helper: `"Example: https://github.com/owner/repository"`.
- Neutral `InlineAlert` noting that only public repositories are supported and linking to the **Data & privacy disclosure** dialog.
- Primary button: `"Start indexing"`, secondary link: `"Cancel"`.

### 8.2 Question composer (`S5`)
- **Compact single-row toolbar** above the textarea:
  - Left: `ToggleChips` (`All`, `Code`, `Docs`, `Commits`, `Issues & PRs`).
  - Right: `"Filter path"` toggle button that reveals an inline mono prefix input (`packages/next/src/...`) when clicked.
- Auto-growing textarea (`1` to `5` lines, max `2,000` characters). Character counter appears only at `>= 1,800` characters.
- Primary `"Send"` button; while streaming it switches to `"Stop"` (aborts `AbortController` and marks the answer `"Answer interrupted."`).
- Footer line: `QuotaIndicator` on the left, `"Enter to send · Shift+Enter for new line"` on the right.

---

## 9. Loading, Empty, and Error States

Copy tone: plain, literal, developer-friendly, no blame, no exclamation marks.

### 9.1 Loading
| Context | Pattern |
|---|---|
| First load of async lists | Skeleton rows matching final layout |
| Indexing (`S4`) | Live file ticker (`Parsing packages/next/src/server/app-render.tsx`) + `ProgressStages` with counts + note `"You can leave this page. Indexing continues in the background."` |
| Answer before first token | Status line `"Searching AST index…"` then `"Writing answer with sources…"` (from SSE `status` events). No bouncing dots. |
| Answer streaming | Tokens append directly as received. Sources render in `SourceList` upon completion. |

### 9.2 Empty
| Context | Title and body | Action |
|---|---|---|
| No repositories (`S2`) | `"No repositories indexed yet."` `"Paste a public GitHub URL to parse its syntax tree and start asking questions."` | Primary: `"Add repository"`. Link: `"Explore sample repository"` |
| New thread (`S5`) | `"Ask a question about {owner/name}"` + 3 clickable starter question buttons | Click fills and sends |
| No guide yet (`S7`) | `"No onboarding guide yet."` `"Generate a structured guide covering architecture, entry points, and local setup with sources."` | `"Generate guide"` |
| Retrieval found nothing | Normal answer: `"I couldn't find evidence for that in this repository."` + suggestion to narrow path | `"Filter path"` |

### 9.3 Error & API code mapping
| Code / Situation | Presentation & Copy |
|---|---|
| Invalid repo URL (`S3`) | Inline error under URL field: `"Enter a valid public GitHub repository URL, such as https://github.com/owner/repository."` |
| `quota_exceeded` | Warning alert: `"You've used all {limit} questions for today. Quota resets at {time}."` For global demo exhaustion (`global_question`): `"Demo daily limit reached (resets at {time}). Watch the walkthrough video in the repository README or check back after reset."` |
| `repo_limit_reached` | Inline alert: `"You've reached the limit of {n} repositories. Delete one to add another."` |
| `reindex_cooldown` | Helper/alert: `"This repository was re-indexed recently. You can re-index again in {time}."` |
| `llm_unavailable` / `upstream_timeout` | Inline alert in thread with **Try again**: `"The answer service didn't respond. Try again."` |
| Answer interrupted | Neutral notice under partial answer: `"Answer interrupted."` |
| Not found or unauthorized (`S10`) | Centered card: `"We couldn't find that page"` · `"The repository may be private, deleted, or the link may be incorrect."` + `"Back to repositories"` (or `"Back to home"`) + muted monospace `Request ID: req_...` |

---

## 10. Interactions and Animation

- **Motion tokens:** `duration-fast` `100ms` (hover, focus, tooltips), `duration-base` `150ms` (panel open/close), `duration-slow` `200ms` (dialogs, toasts).
- Animate only **opacity and transform**. Respect `prefers-reduced-motion`.
- **Citation hover & click:** Hovering or focusing `[n]` displays a compact mono tooltip (`file:lines`). Clicking `[n]` or any `SourceList` item opens `SourceViewer` (`S6`), auto-collapses the thread sidebar on viewports `< 1360px`, and moves focus to the `SourceViewer` path heading. Pressing `Esc` closes `SourceViewer` and returns focus to the triggering `[n]` marker.
- **Collapsible Threads sidebar:** `"Threads"` toggle button in the conversation toolbar shows/hides the `240px` thread list at any viewport width.

---

## 11. Responsive Behavior

| Breakpoint | Layout |
|---|---|
| `≥ 1360px` | Full workspace: `240px` thread list, fluid conversation (`720px` max), and `420px` `SourceViewer` side by side |
| `1024px–1359px` | `SourceViewer` overlays the right side of the conversation; thread list auto-collapses when `SourceViewer` opens |
| `640px–1023px` | Single column; inline breadcrumb collapses; guide TOC stacks above article; inspector stacks to 1 column |
| `< 640px` | Single column; `SourceViewer` opens as full-width sheet; interactive controls enforce `44px` minimum height |

---

## 12. Accessibility (WCAG 2.2 AA)

1. **Contrast:** Minimum 4.5:1 for normal text and 3:1 for large text and UI boundaries in both light and dark themes.
2. **Keyboard & Focus:** Skip-to-content link first; `2px` solid `accent` outline with `2px` offset on `:focus-visible`; focus-trapped modals (`ConfirmDialog`) with `Esc` dismissal.
3. **Semantics:** Proper landmarks (`header`, `nav`, `main`, `aside`), single `h1` per view, `role="tablist"` / `role="tab"` with `aria-selected`, real `<table>` markup with `<th scope="col">`.
4. **Live regions:** `aria-live="polite"` on toast notifications and indexing progress; streaming answers announce start and completion rather than token-by-token spam.
5. **Non-color cues:** Every status badge, alert, filter chip, and source-type tag pairs color with an outline icon and explicit text label.

---

## 13. Page-Level Specifications (`S1`–`S10`)

### S1: Landing & Sign-In
Single left-aligned column (`max-width: 720px`), no hero art, no benchmark bar charts:
1. **Headline (`h1`, `text-3xl`):** `"Ask how any public codebase works, with exact sources."` (`"with exact sources"` underlined with `3px` `accent-2` coral).
2. **Lead paragraph:** `"Index any public GitHub repository into syntax-aware code chunks. Get grounded architectural answers linked directly to files, commits, and line numbers."`
3. **Primary & secondary CTAs:** Primary `"Explore sample repository"` (navigates to `S5` in read-only sample mode) and secondary `"Sign in with GitHub"`.
4. **Instant-try URL input:** `"Try a public URL"` (`github.com/vercel/next.js`) + `"Explore"` button.
5. **Live Evidence Preview (`--accent-subtle` band):** Real interactive question, prose answer with hoverable `[1]` `[2]` `[3]` `CitationMarker` chips, and color-coded `SourceList` tags (`Code`, `Doc`, `Commit`, `Issue / PR`) that open `S6 SourceViewer` on click.
6. **Footer:** `"Public GitHub repositories only."` + `"Data & privacy disclosure"` modal link.

### S2: Repositories
Header row with `h1` `"Repositories"`, tabular quota subtitle (`"2 of 3 repositories indexed"`), and primary `"Add repository"` button. Semantic `Table` with columns: **Repository** (mono link) · **Status** (`StatusBadge`) · **Chunks** (tabular figure count) · **Commit** (7-char mono SHA + copy button) · **Last indexed** · **Actions** (`Settings`, `Delete`). Empty state renders the `32px` coral-tinted icon tile.

### S3: Add Repository
Centered `560px` card: `h1` `"Add repository"`, `"Public GitHub repository URL"` `TextInput` with inline error support, neutral disclosure `InlineAlert`, primary `"Start indexing"` button, and `"Cancel"` link.

### S4: Indexing Progress
`720px` column: breadcrumb, mono repo title + `StatusBadge`, `"Ask a question"` primary button, live monospace file ticker (`Parsing packages/next/src/server/app-render.tsx`), 4-step `ProgressStages` (`Cloning repository` → `Parsing AST symbols` → `Generating embeddings` → `Building search index`), and collapsible `"Files using line-based fallback (18)"` `<details>`.

### S5: Repository Workspace (`Ask`)
Three-pane layout under the unified `48px` `TopBar`:
- **Left (`240px`, collapsible):** `"New thread"` button + thread history list.
- **Center (fluid, `720px` inner):** Top control strip (`Threads` toggle + commit/chunk count), document-style turns (semibold `text-lg` question, prose answer with `[n]` tooltips, 3-tone `CodeBlock`, `SourceList`, and signed-in-only `FeedbackControl`), and compact bottom composer (`ToggleChips` + collapsible `"Filter path"` + auto-growing `Textarea` + `Send`/`Stop` + `QuotaIndicator`).
- **Right (`420px`, `S6 SourceViewer`):** Opens on citation/source click.

### S6: Source Viewer
Side panel displaying `SourceTypeTag`, middle-truncated path heading, line range + symbol metadata, 3-tone `CodeBlock` with cited lines highlighted in `accent-subtle`, commit SHA, and `"Open on GitHub ↗"` external link.

### S7: Onboarding Guide
Sticky `240px` `TableOfContents` + `720px` article: `h1` `"Architecture & Onboarding Guide"`, `VersionSelect` (`v1.2 · 8f3a1c9`), `"Download .md"` button, `"Regenerate"` button (prompts sign-in in sample mode), and sectioned Markdown content with clickable `[n]` `CitationMarker` chips.

### S8: Chunk Inspector (`Files`)
Executive coverage banner (`"94% of files parsed into complete AST functions and classes; 6% used line-based fallback."`) above a two-pane split: left `320px` `FileList` (path prefix filter + `All · AST · Fallback` chips) and right `ChunkCard` list showing symbol name, kind, `ast`/`fallback` badge, line range, token count, and expandable source preview.

### S9: Repository Settings
Stacked `720px` sections: **Index metadata** (status, commit SHA, file & chunk counts, last indexed, `"Re-index repository"` button with cooldown note) and bordered **Danger zone** (`"Delete repository"` button opening the focus-trapped typed-name `ConfirmDialog`).

### S10: Error Page
Centered `560px` card: `h1` `"We couldn't find that page"`, neutral 1-sentence explanation, primary `"Back to repositories"` / `"Back to home"` button, and muted monospace `Request ID: req_...`.

---

## 14. Writing Style

- Plain, literal, developer-friendly, sentence case.
- Buttons name the concrete action: `"Explore sample repository"`, `"Add repository"`, `"Start indexing"`, `"Ask a question"`, `"Download .md"`, `"Re-index repository"`, `"Delete repository"`.
- Consistent vocabulary: **Repository, Source(s), Guide, Index, Chunk, Thread**.
- Never blame the user. Never use `"Oops"`, `"Whoops"`, or exclamation marks.

---

## 15. Decisions Record

| ID | Decision | Status / Value |
|---|---|---|
| DS-1 | Styling approach | Plain CSS with CSS custom properties in `tokens.css`. No Tailwind or UI component library. |
| DS-2 | Icon set | Single open-source `1.5px` outline icon set (`16px` / `20px`). |
| DS-3 | Theme switching | Follows system theme by default plus a minimal Sun/Moon `IconButton` in `TopBar` (`data-theme="dark"`). |
| DS-4 | Syntax highlighting | Restrained 3-tone semantic contrast (`syn-comment`, `syn-keyword`, `syn-literal`) meeting WCAG AA in both themes. |
| DS-5 | Landing page primary action | `"Explore sample repository"` primary, `"Sign in with GitHub"` secondary, plus an instant-try public URL input. |
| DS-6 | Stop button during streaming | Included. Aborts `AbortController` and marks the answer `"Answer interrupted."` |
| DS-7 | Typeface pair | IBM Plex Sans and IBM Plex Mono (weights 400, 500, 600). |
| DS-8 | Dual accent & tag colors | Teal (`accent`) for actions/sources, Coral (`accent-2`) for wordmark square, active tab underline, and emphasis; 4 color-coded source-type tags. |
| DS-9 | Landing page evidence focus | Live interactive question + answer + source tags on `--accent-subtle` band (unverified benchmark bar charts removed). |
| DS-10 | Unified TopBar & Sample Access | Single `48px` `TopBar` houses wordmark, inline breadcrumb, and `RepoTabs`. All 4 tabs remain accessible in read-only sample mode. |
