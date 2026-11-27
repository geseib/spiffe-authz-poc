# Weekly ops dashboard (sample data)

`index.html` and the CSVs are the source of the "real-time entitlements" weekly-ops KPI dashboard.
All numbers are **sample data** for illustration: decision latency, staleness, revocation time,
unused-permission burn-down, legacy-to-new migration, and denial breakdowns.

Note: `index.html` was built for the Claude dashboard runtime (it calls `dash.calc`/`dash.draw` against the datasets),
so opening it directly in a browser will not render the charts. The CSVs are plain data you can load into any BI tool.
