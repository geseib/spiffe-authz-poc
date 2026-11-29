# Explainer, slides and animated workflow

Static, self-contained pages (open directly in a browser, or serve the folder):

- `index.html`: "Identity and entitlements for the age of AI agents", the layered explainer. The **Present as slides** button (or `#present`) opens a 24-slide deck (slide 17 launches the walkthrough; Esc there returns to the slide) for large rooms; use ← → to move, M for the slide menu, Esc to exit.
- `v2.html`: restructured version of the explainer for comparison (lighter opening chapter, wire view for bearer vs proof of possession, token before/after, Cedar presets and shuffle, real-time chapter split into "Where facts come from" and "Late facts"). Each version links to the other.
- `products.html`: "Who issues the identities?", the workload identity products and deployments page (upstream SPIRE, Red Hat, Defakto, Teleport, Greymatter.io, Vault, Aembit, cloud-native), with a route filter, comparison table and a shortlist tool.
- `quiz.html`: "Check your understanding", 20 scenario questions (new situations, not recall) with feedback on every option, topic filter and progress kept in the browser.
- `workflow.html`: "One request, step by step", a 36-step animated walkthrough of an agent in AWS writing to Postgres in GCP via SPIRE, token exchange, mTLS, Cedar, Dogwood and CAEP. Link to a step with `#step-N`.

Only external dependency: Google Fonts (Figtree, JetBrains Mono); pages fall back to system fonts offline.
