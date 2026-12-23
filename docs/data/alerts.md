SignalDesk found sources that failed 3 or more runs in a row, even after self-healing.

- **Senate committee hearings and meetings** (`senate-committees`): Every strategy failed (6 run(s) in a row).
  - senate_xml https://www.senate.gov/general/committee_schedules/hearings.xml -> no_items 0 items
- **ARPA-E Investor Hub (companies raising money)** (`arpa-e-investor-hub`): Every strategy failed (4 run(s) in a row).
  - rendered https://arpa-e.energy.gov/investor-hub -> render_error Page.goto: Timeout 30000ms exceeded.
Call log:
  - navigating to "https://arpa-e.energy.gov/investor-hub", waiting until "domcontentloaded"


Fix: open sources.yaml and update the url, add alt_urls, or set enabled: false.