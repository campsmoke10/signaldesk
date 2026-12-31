SignalDesk found sources that failed 3 or more runs in a row, even after self-healing.

- **Senate committee hearings and meetings** (`senate-committees`): Every strategy failed (14 run(s) in a row).
  - senate_xml https://www.senate.gov/general/committee_schedules/hearings.xml -> no_items 0 items

Fix: open sources.yaml and update the url, add alt_urls, or set enabled: false.