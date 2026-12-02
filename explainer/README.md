# Explainer, slides and animated workflow

Static, self-contained pages (open directly in a browser, or serve the folder):

- `index.html`: "Identity and entitlements for the age of AI agents", the layered explainer (formerly version 2: lighter opening chapter, wire view for bearer vs proof of possession, token before/after, Cedar presets and shuffle, "Late facts" chapter). The **Present as slides** button (or `#present`) opens a 24-slide deck (slide 17 launches the walkthrough; Esc there returns to the slide); use ← → to move, M for the slide menu, Esc to exit.
- `v1.html`: the original structure, hidden behind a flag. Open any page with `?flags=v1` to turn it on in that browser (a v1/v2 switch appears in the site bar and on the home page); a bare `?flags` turns it off. Without the flag, `v1.html` redirects to `index.html`. `v2.html` redirects to `index.html` for old links.
- `products.html`: "Who issues the identities?", the workload identity products and deployments page (upstream SPIRE, Red Hat, Defakto, Teleport, Greymatter.io, Vault, Aembit, cloud-native), with a route filter, comparison table and a shortlist tool.
- `quiz.html`: "Check your understanding", 20 scenario questions (new situations, not recall) with feedback on every option, topic filter and progress kept in the browser.
- `workflow.html`: the animated walkthrough, in nine parts. Each part opens with what is about to happen, steps through it (terms have hover definitions), and ends with a review whose callouts jump back to the key steps. Part 8 shows an owner withdrawing an agent in SpiceDB and why the ZedToken matters. `?deck=N` opens it in large type with Esc back to slide N.

Only external dependency: Google Fonts (Figtree, JetBrains Mono); pages fall back to system fonts offline.

- `glossary.js`: the one glossary every page uses (140 entries, including every acronym on the site). `terms.js` underlines the first use of each glossary term in every section and self-contained box, and shows its definition in a tooltip; it re-applies when interactives redraw.
- Every interactive section opens with a "Try it" brief: what it shows, what to do, and what to look for.
